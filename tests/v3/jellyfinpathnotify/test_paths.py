import importlib.util
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
import unittest


SOURCE = Path(__file__).resolve().parents[3] / "plugins.v3/jellyfinpathnotify/paths.py"
spec = importlib.util.spec_from_file_location("jellyfin_notification_paths", SOURCE)
paths = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paths)


def file_item(path, *, storage="local", kind="file"):
    return {"path": path, "storage": storage, "type": kind}


def complete(**result):
    return {"transferinfo": {"success": True, **result}}


class MappingTests(unittest.TestCase):
    def test_overlapping_roots_and_literal_spaces(self):
        mappings = paths.parse_mappings("""
            # 电影和音乐共用一块数据卷
            /mp => /shared
            /mp/音乐 => /srv/Fixture Library/音乐
            /mp/音乐/ => /srv/Fixture Library/音乐/
        """)
        self.assertEqual(mappings, (
            (PurePosixPath("/mp/音乐"), PurePosixPath("/srv/Fixture Library/音乐")),
            (PurePosixPath("/mp"), PurePosixPath("/shared")),
        ))
        result = complete(target_item=file_item("/mp/音乐/Art/Album/01.FLAC"))
        self.assertEqual(paths.target_directories(result, mappings), ("/srv/Fixture Library/音乐/Art/Album",))

    def test_invalid_mappings_fail_as_a_whole_with_line_number(self):
        for line in (
                "/ => /library", "/mp => /", "relative => /library", "/mp => ../library",
                "/mp/. => /library", "/mp => /library/a/../b", "/mp => //server/share",
                r"C:\media => /library", "/mp => /a => /b", "/mp => /different"):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "第 2 行"):
                paths.parse_mappings("/mp => /library\n" + line)
        self.assertEqual(paths.parse_mappings("  # no mappings\n"), ())


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.mappings = paths.parse_mappings("/mp/films => /jf/films\n/mp/tv => /jf/tv\n/mp/music => /jf/music")

    def targets(self, event):
        return paths.target_directories(event, self.mappings)

    def test_each_episode_uses_its_season_not_the_show_root(self):
        info = SimpleNamespace(success=True,
                               target_diritem=SimpleNamespace(storage="local", type="dir", path="/mp/tv/Show"),
                               target_item=SimpleNamespace(storage="local", type="file", path="/mp/tv/Show/S02/1.mp4"),
                               file_list_new=["/mp/tv/Show/S01/1.mkv", "/mp/tv/Show/S01/2.mkv",
                                              "/mp/tv/Show/S01/2.srt", "/mp/tv/Show/S02/1.mp4"])
        self.assertEqual(self.targets(SimpleNamespace(transferinfo=info)), ("/jf/tv/Show/S01", "/jf/tv/Show/S02"))

    def test_multiple_tracks_notify_the_album_once(self):
        event = complete(target_diritem=file_item("/mp/music/Artist", kind="dir"), file_list_new=[
            "/mp/music/Artist/Album/01.flac", "/mp/music/Artist/Album/02.m4a",
            "/mp/music/Artist/Album/folder.jpg", "/mp/music/Artist/Album/01.lrc",
        ])
        self.assertEqual(self.targets(event), ("/jf/music/Artist/Album",))

    def test_direct_file_uses_exact_path_and_nested_film_uses_parent(self):
        self.assertEqual(self.targets(complete(target_item=file_item("/mp/films/One.mkv"))), ("/jf/films/One.mkv",))
        self.assertEqual(self.targets(complete(target_item=file_item("/mp/films/Two/Two.mkv"))), ("/jf/films/Two",))

    def test_never_selects_an_ancestor_of_another_mapped_library(self):
        mappings = paths.parse_mappings("/mp => /jf\n/special => /jf/nested/tv")
        self.assertEqual(paths.target_directories(complete(target_item=file_item("/mp/nested/Film.mkv")), mappings),
                         ("/jf/nested/Film.mkv",))

    def test_destination_storage_must_be_local(self):
        remote = file_item("/mp/films/F/F.mp4", storage="smb")
        local = file_item("/mp/films/F/F.mp4")
        folder = file_item("/mp/films/F", kind="dir")
        for event in (complete(fileitem=local, target_item=remote),
                      complete(target_diritem=folder, target_item=remote),
                      complete(file_list_new=["/mp/films/F/F.mp4"]),
                      complete(target_item={"type": "file", "path": local["path"]})):
            with self.subTest(event=event):
                self.assertEqual(self.targets(event), ())
        self.assertEqual(self.targets(complete(fileitem=remote, target_item=local)), ("/jf/films/F",))

    def test_directory_or_metadata_alone_never_triggers_library_scan(self):
        root = file_item("/mp/films", kind="dir")
        event = complete(target_item=root, target_diritem=root, file_list_new=[
            "/mp/films/poster.jpg", "/mp/films/sub.srt", "/mp/films/movie.nfo", "/mp/films/album.lrc",
        ])
        self.assertEqual(self.targets(event), ())
        self.assertEqual(self.targets(complete(target_diritem=root)), ())
        self.assertEqual(self.targets(complete(fileitem=file_item("/mp/films/source.mkv"))), ())
        self.assertEqual(self.targets(complete(target_item=file_item("/mp/films/D.mkv", kind="dir"))), ())

    def test_failed_skipped_and_incomplete_receipts(self):
        target = file_item("/mp/films/F/F.mp4")
        for event in (complete(success=False, target_item=target), complete(overwrite_skipped=True, target_item=target),
                      {"transferinfo": {"target_item": target}}, {}, None):
            with self.subTest(event=event):
                self.assertEqual(self.targets(event), ())

    def test_segment_matching_and_unsafe_event_paths(self):
        for path in ("/mp/films2/hello.mp4", "/mp/films/a/../b.mkv", "/mp/films/./b.mkv", "//mp/films/a.mp4",
                     "/mp/films//b.mkv", "smb:/mp/films/b.mp4", "../movie.mp4", "/mp/films/a.mkv/", "/",
                     "/mp/films/a\x00b.mkv", r"/mp/films/a\b.mkv"):
            with self.subTest(path=path):
                self.assertEqual(self.targets(complete(target_item=file_item(path))), ())


if __name__ == "__main__":
    unittest.main()
