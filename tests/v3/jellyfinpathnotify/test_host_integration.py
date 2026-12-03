"""Exercise the installed plugin in a fresh, network-isolated MoviePilot host."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
from threading import Thread
import time
import unittest
from urllib.parse import urlsplit


PLUGIN_ID = "JellyfinPathNotify"
SERVER_NAME = "Fixture Jellyfin"
BASE = "/fixture-jellyfin"
NOTIFY = BASE + "/Library/Media/Updated"
ROOTS = {"films": "电影", "shows": "电视剧", "music": "音乐"}


@contextmanager
def jellyfin_fixture():
    """Record all writes, including requests to unexpected routes or full scans."""
    posts = []
    secret = secrets.token_hex(24)
    user = {"Id": "1" * 32, "Name": "fixture-admin", "Policy": {
        "IsAdministrator": True, "EnableAllFolders": True, "IsDisabled": False,
    }}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            documents = {
                BASE + "/Users": [user],
                BASE + "/System/Info": {"Id": "2" * 32, "Version": "12.4"},
                BASE + "/System/Info/Public": {"Id": "2" * 32, "Version": "12.4"},
            }
            body = json.dumps(documents.get(path, {})).encode()
            self.send_response(200 if path in documents else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            data = self.rfile.read(length)
            valid_auth = f'Token="{secret}"' in self.headers.get("Authorization", "")
            posts.append((self.path, valid_auth, json.loads(data) if data else None))
            self.send_response(204 if self.path == NOTIFY and valid_auth else 400)
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{BASE}", secret, posts
        finally:
            server.shutdown()
            thread.join()


def file_item(path, kind="file"):
    return {"path": path, "storage": "local", "type": kind}


def receipt(media_type, targets, *, success=True):
    from app.schemas.event import TransferResultContractData

    source = "/not-a-library/downloads/untouched-source.mkv"
    result = {"success": success, "file_list": [source], "file_list_new": targets}
    if targets:
        result["target_item"] = file_item(targets[0])
        result["target_diritem"] = file_item(str(Path(targets[0]).parent), "dir")
    return TransferResultContractData.model_validate({
        "fileitem": file_item(source), "mediainfo": {"type": media_type}, "transferinfo": result,
    })


@unittest.skipUnless(os.environ.get("MP_JELLYFIN_PATH_NOTIFY_HOST_TEST") == "1", "isolated MoviePilot host required")
class HostIntegrationTest(unittest.TestCase):
    def assert_ok(self, response):
        response.raise_for_status()
        envelope = response.json()
        self.assertTrue(envelope.get("success"), envelope.get("message"))
        return envelope.get("data")

    def test_local_install_configuration_and_transfer_events(self):
        # In particular, never bootstrap an existing NAS installation.
        self.assertEqual({p.name for p in Path("/sys/class/net").iterdir()}, {"lo"})
        self.assertEqual(os.environ.get("CONFIG_DIR"), "/config")
        mounts = Path("/proc/self/mountinfo").read_text().splitlines()
        self.assertTrue(any(line.split()[4] == "/config" and " - tmpfs " in line for line in mounts))

        from app.application.plugin.runtime import get_plugin_manager
        from app.factory import create_app
        from app.schemas.types import EventType
        from app.sdk.events import eventmanager
        from starlette.testclient import TestClient

        with jellyfin_fixture() as (url, secret, posts), TestClient(create_app()) as api:
            self.assertFalse(self.assert_ok(api.get("/api/v1/login/initialization"))["initialized"])
            key = secrets.token_hex(20)
            password = secrets.token_hex(16) + "!"
            self.assert_ok(api.post("/api/v1/login/initialization", json={
                "username": "fixture-admin", "password": password, "confirm_password": password, "api_key": key,
            }))
            api.headers.update({"X-API-KEY": key})
            self.assert_ok(api.post("/api/v1/system/setting/MediaServers", json=[{
                "name": SERVER_NAME, "type": "jellyfin", "enabled": True, "config": {"host": url, "apikey": secret},
            }]))

            manager = get_plugin_manager()
            deadline = time.monotonic() + 15
            while manager.is_plugin_settling() or manager.get_plugin_lifecycle_activity():
                self.assertLess(time.monotonic(), deadline, "isolated plugin startup did not settle")
                time.sleep(0.05)

            options = self.assert_ok(api.get(f"/api/v1/plugin/source/{PLUGIN_ID}/options"))
            candidates = [c for c in options["candidates"] if c["source_type"] == "local"]
            self.assertEqual(len(candidates), 1)
            self.assert_ok(api.get(f"/api/v1/plugin/install/{PLUGIN_ID}", params={"repo_url": candidates[0]["repo_url"]}))
            form = self.assert_ok(api.get(f"/api/v1/plugin/form/{PLUGIN_ID}"))
            self.assertFalse(form["model"].get("enabled"))
            fields = {f["props"]["model"]: f for f in form["conf"][0]["content"]}
            self.assertIn(SERVER_NAME, fields["server"]["props"]["items"])
            self.assertEqual(fields["mappings"]["component"], "VTextarea")
            mappings = "\n".join(f"/mp/{k} => /Jellyfin Fixture/{v}" for k, v in ROOTS.items())
            config = dict(form["model"], enabled=True, server=SERVER_NAME, mappings=mappings)
            self.assert_ok(api.put(f"/api/v1/plugin/{PLUGIN_ID}", json=config))
            saved = self.assert_ok(api.get(f"/api/v1/plugin/{PLUGIN_ID}"))
            self.assertEqual({k: saved[k] for k in config}, config)
            self.assertTrue(manager.running_plugins[PLUGIN_ID].get_state())

            def handlers(kind):
                return [h for h in eventmanager.broadcast_handler_ids(kind) if PLUGIN_ID.lower() in h.lower()]

            subscription = handlers(EventType.TransferComplete)
            self.assertEqual(len(subscription), 1)
            for kind in (EventType.TransferFailed, EventType.SubtitleTransferComplete, EventType.AudioTransferComplete):
                self.assertEqual(handlers(kind), [])

            # Dispatch to the installed subscriber via the host event bus. Other MoviePilot
            # subscribers are unrelated and must not attempt to operate on these fixture paths.
            def dispatch(media_type, targets, *, success=True):
                eventmanager.send_event_strict(EventType.TransferComplete, receipt(media_type, targets, success=success),
                                               handler_id=subscription[0])

            first = "/mp/shows/Fixture Show/Season 01/E01.mkv"
            second = "/mp/shows/Fixture Show/Season 01/E02.mkv"
            dispatch("电视剧", [first, second, first])
            dispatch("电视剧", [second])
            dispatch("电影", ["/mp/films/Fixture Film/Fixture Film.mkv"])
            dispatch("音乐", ["/mp/music/Artist/New Album/01.flac", "/mp/music/Artist/New Album/cover.jpg"])
            dispatch("电影", ["/mp/films/Standalone.mkv"])
            dispatch("电影", ["/mp/films/Failure/NotCreated.mkv"], success=False)
            dispatch("电影", ["/other-root/Unmapped.mkv"])
            dispatch("电影", [])  # only a download source path exists

            expected = ["/Jellyfin Fixture/电视剧/Fixture Show/Season 01"] * 2 + [
                "/Jellyfin Fixture/电影/Fixture Film", "/Jellyfin Fixture/音乐/Artist/New Album",
                "/Jellyfin Fixture/电影/Standalone.mkv",
            ]
            self.assertEqual(posts, [(NOTIFY, True, {"Updates": [{"Path": p, "UpdateType": "Created"}]}) for p in expected])
            self.assert_ok(api.put(f"/api/v1/plugin/{PLUGIN_ID}", json=dict(config, enabled=False)))
            self.assertFalse(manager.running_plugins[PLUGIN_ID].get_state())
            for handler in handlers(EventType.TransferComplete):
                eventmanager.send_event_strict(EventType.TransferComplete, receipt("电视剧", [first]), handler_id=handler)
            self.assertEqual(len(posts), len(expected))


if __name__ == "__main__":
    unittest.main()
