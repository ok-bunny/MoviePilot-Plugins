"""Exercise the plugin against MoviePilot's event model and an in-memory qB client."""

import importlib
import os
from pathlib import Path
import secrets
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.sdk.events import Event
from app.schemas.event import DownloadAddedContractData
from app.schemas.types import EventType


DOWNLOADER = "Fixture qB"
TORRENT_HASH = "1" * 40


class FakeQB:
    """Only the qB endpoints used for category assignment exist in this fake."""

    def __init__(self):
        self.torrent = {
            "hash": TORRENT_HASH,
            "auto_tmm": False,
            "category": "",
            "save_path": "/data/incoming",
            "tags": "keep-this-tag",
        }
        self.preferences = {"use_category_paths_in_manual_mode": False}
        self.categories = {}
        self.created = []
        self.assigned = []

    def torrents_info(self, *, torrent_hashes):
        return [self.torrent.copy()] if torrent_hashes == self.torrent["hash"] else []

    def app_preferences(self):
        return self.preferences.copy()

    def torrents_categories(self):
        return self.categories.copy()

    def torrents_create_category(self, *, name):
        self.categories[name] = {"name": name, "savePath": ""}
        self.created.append(name)

    def torrents_set_category(self, *, category, torrent_hashes):
        if torrent_hashes != self.torrent["hash"] or category not in self.categories:
            raise AssertionError("unexpected task or category")
        self.torrent["category"] = category
        self.assigned.append((torrent_hashes, category))


def download_payload(media_type="电影", category_path=None, site="Fixture PT"):
    media = {"type": media_type}
    if category_path:
        media["classification"] = {"effective": {"category_path": category_path}}
    return {
        "hash": TORRENT_HASH,
        "downloader": DOWNLOADER,
        "task_action": "created",
        "context": {"media_info": media, "torrent_info": {"site_name": site}},
    }


class QBCategoryRulesTests(unittest.TestCase):
    def setUp(self):
        from app.plugins import qbcategoryrules

        # Unit cases only exercise the rule handler. The host test starts the real SDK lifecycle.
        with patch.object(qbcategoryrules._PluginBase, "__init__", return_value=None):
            self.plugin = qbcategoryrules.QBCategoryRules()
        self.client = FakeQB()
        self.service = SimpleNamespace(type="qbittorrent", instance=SimpleNamespace(qbc=self.client))
        lookup = patch.object(qbcategoryrules, "DownloaderHelper")
        self.helper = lookup.start().return_value
        self.addCleanup(lookup.stop)
        self.helper.get_service.return_value = self.service
        self.configure()

    def configure(self, **options):
        config = {"enabled": True, "downloaders": [DOWNLOADER]}
        self.plugin.init_plugin({**config, **options})

    def deliver(self, payload):
        self.plugin.download_added(Event(EventType.DownloadAdded, payload))

    def assert_no_writes(self):
        self.assertEqual(self.client.created, [])
        self.assertEqual(self.client.assigned, [])

    def test_default_categories_idempotence_and_preserved_location(self):
        for media_type in ("音乐", "电影", "电视剧"):
            with self.subTest(media_type=media_type):
                self.client.torrent["category"] = ""
                payload = download_payload(media_type)
                self.deliver(payload)
                self.deliver(payload)
                self.assertEqual(self.client.torrent["category"], media_type)
                self.assertEqual(self.client.created.count(media_type), 1)
                self.assertEqual(self.client.assigned.count((TORRENT_HASH, media_type)), 1)
                self.assertEqual(self.client.torrent["save_path"], "/data/incoming")
                self.assertEqual(self.client.torrent["tags"], "keep-this-tag")
        self.helper.get_service.assert_called_with(name=DOWNLOADER, type_filter="qbittorrent")

    def test_effective_anime_category_full_path_and_last_segment(self):
        for pattern in ("动画/国漫", "国漫"):
            with self.subTest(pattern=pattern):
                self.configure(rules=f"动画 | 电视剧 | {pattern}\n普通剧 | 电视剧")
                self.client.torrent["category"] = ""
                payload = download_payload("电视剧", ["动画", "国漫"])
                self.deliver(DownloadAddedContractData.model_validate(payload))
                self.assertEqual(self.client.torrent["category"], "动画")

    def test_metadata_genre_does_not_override_library_category(self):
        self.configure(rules="动画 | 电影 | 动画电影\n普通电影 | 电影")
        payload = download_payload()
        payload["context"]["media_info"]["metadata_category"] = "动画电影"
        self.deliver(DownloadAddedContractData.model_validate(payload))
        self.assertEqual(self.client.torrent["category"], "普通电影")

    def test_site_path_globs_case_and_first_match(self):
        self.configure(rules=(
            "# label | type | category | site | path\n"
            "音乐/精选 | 音? | | fixture* | /DATA/incom?ng\n"
            "其他 | *"
        ))
        self.deliver(download_payload("音乐"))
        self.assertEqual(self.client.torrent["category"], "音乐/精选")
        self.client.torrent["category"] = ""
        self.deliver(download_payload("音乐", site="another site"))
        self.assertEqual(self.client.torrent["category"], "其他")

    def test_large_rule_set_and_literal_brackets(self):
        fillers = [f"Group {n} | 电影 | | site-{n}" for n in range(260)]
        self.configure(rules="\n".join(fillers + ["Bracket | 电影 | | [m]*"]))
        self.deliver(download_payload(site="m-test"))
        self.assert_no_writes()
        self.deliver(download_payload(site="[M]-test"))
        self.assertEqual(self.client.assigned, [(TORRENT_HASH, "Bracket")])

    def test_existing_category_requires_explicit_replacement(self):
        self.client.torrent["category"] = "手动"
        self.deliver(download_payload())
        self.assert_no_writes()
        self.configure(replace_existing=True)
        self.client.categories["电影"] = {"name": "电影", "savePath": ""}
        self.deliver(download_payload())
        self.assertEqual(self.client.created, [])
        self.assertEqual(self.client.assigned, [(TORRENT_HASH, "电影")])

    def test_auto_management_and_unavailable_management_state_skip(self):
        self.configure(replace_existing=True)
        for auto in (True, None):
            with self.subTest(auto_tmm=auto):
                self.client.torrent["auto_tmm"] = auto
                self.deliver(download_payload())
                self.assert_no_writes()
        self.client.torrent["auto_tmm"] = False
        for use_paths in (True, None):
            with self.subTest(use_paths=use_paths):
                self.client.preferences["use_category_paths_in_manual_mode"] = use_paths
                self.deliver(download_payload())
                self.assert_no_writes()

    def test_task_must_still_match_snapshot_before_assignment(self):
        for changed in ({"save_path": "/changed"}, {"category": "manually edited"}, {"auto_tmm": True}):
            with self.subTest(changed=changed):
                original = self.client.torrent.copy()
                self.client.categories["电影"] = {"name": "电影", "savePath": ""}
                with patch.object(self.client, "torrents_info", side_effect=[
                    [original], [{**original, **changed}],
                ]):
                    self.deliver(download_payload())
                self.assert_no_writes()

    def test_recheck_global_mode_before_assignment(self):
        self.client.categories["电影"] = {"name": "电影", "savePath": ""}
        with patch.object(self.client, "app_preferences", side_effect=[
            {"use_category_paths_in_manual_mode": False}, {"use_category_paths_in_manual_mode": True},
        ]):
            self.deliver(download_payload())
        self.assert_no_writes()

    def test_new_task_visible_one_read_later(self):
        torrent = self.client.torrent.copy()
        with patch("app.plugins.qbcategoryrules.sleep") as pause, patch.object(
            self.client, "torrents_info", side_effect=[[], [torrent], [torrent]]
        ):
            self.deliver(download_payload())
        pause.assert_called_once()
        self.assertEqual(self.client.assigned, [(TORRENT_HASH, "电影")])

    def test_scope_and_invalid_event_guards(self):
        for update in ({"task_action": "reused"}, {"task_action": "appended"}, {"task_action": "resumed"},
                       {"hash": "wrong"}, {"hash": "2" * 40}, {"downloader": "unselected"}, {"context": None}):
            with self.subTest(update=update):
                self.deliver({**download_payload(), **update})
                self.assert_no_writes()
        self.deliver(download_payload("未知"))
        self.assert_no_writes()
        self.service.type = "transmission"
        self.deliver(download_payload())
        self.assert_no_writes()

    def test_invalid_rule_set_and_empty_selection_fail_closed(self):
        for rules in ("", "# no rules", "电影 | 电影\n../unsafe | 音乐", "bad | a | b | c | d | extra"):
            with self.subTest(rules=rules):
                self.configure(rules=rules)
                self.deliver(download_payload())
                self.assertFalse(self.plugin.get_state())
                self.assert_no_writes()
        self.configure(downloaders=[])
        self.deliver(download_payload())
        self.assert_no_writes()
        self.configure(enabled=False)
        self.deliver(download_payload())
        self.assert_no_writes()

    def test_invalid_rule_is_explained_in_settings_form(self):
        self.configure(rules="电影 | 电影\n../invalid | 电视剧")
        form, _ = self.plugin.get_form()
        field = next(x for x in form[0]["content"] if x["props"]["model"] == "rules")
        self.assertIn("第 2 行", str(field["props"]["error-messages"]))


@unittest.skipUnless(os.environ.get("MP_QB_RULES_HOST_TEST") == "1", "requires an isolated MoviePilot container")
class IsolatedHostTests(unittest.TestCase):
    def test_plugin_load_form_configuration_and_event_delivery(self):
        from starlette.testclient import TestClient

        from app.application.configuration import get_configured_system_config
        from app.application.plugin.runtime import get_plugin_manager
        from app.factory import create_app
        from app.schemas.plugin import PluginRuntimeStatus
        from app.schemas.types import SystemConfigKey
        from app.sdk.events import eventmanager

        # This test bootstraps a fresh instance. Never initialize a developer's normal config.
        self.assertEqual(os.environ.get("CONFIG_DIR"), "/config")
        self.assertEqual({p.name for p in Path("/sys/class/net").iterdir()}, {"lo"})
        mounts = Path("/proc/self/mountinfo").read_text().splitlines()
        self.assertTrue(any(l.split()[4] == "/config" and " - tmpfs " in l for l in mounts))
        plugin_id = "QBCategoryRules"
        with TestClient(create_app()) as api:
            self.assertFalse(api.get("/api/v1/login/initialization").json()["data"]["initialized"])
            admin_key = secrets.token_hex(24)
            password = secrets.token_hex(12) + "!"
            init = api.post("/api/v1/login/initialization", json={
                "username": "fixture-admin", "password": password, "confirm_password": password,
                "api_key": admin_key,
            })
            init.raise_for_status()
            self.assertTrue(init.json()["success"])
            api.headers.update({"X-API-KEY": admin_key})
            manager = get_plugin_manager()
            deadline = time.monotonic() + 15
            while manager.is_plugin_settling() or manager.get_plugin_lifecycle_activity():
                if time.monotonic() > deadline:
                    self.fail("MoviePilot plugin startup did not settle")
                time.sleep(0.05)

            # The test mounts local source, so register the package using the host's install-finalization logic.
            get_configured_system_config().set(SystemConfigKey.UserInstalledPlugins, [plugin_id])
            manager.mark_plugin_loadable(plugin_id)
            self.assertEqual(manager.start(plugin_id).get(plugin_id), PluginRuntimeStatus.ACTIVE)
            plugin_module = importlib.import_module("app.plugins.qbcategoryrules")
            self.assertIsInstance(manager.running_plugins[plugin_id], plugin_module.QBCategoryRules)

            qb = FakeQB()
            service = SimpleNamespace(type="qbittorrent", instance=SimpleNamespace(qbc=qb))
            with patch.object(plugin_module, "DownloaderHelper") as helper:
                helper.return_value.get_configs.return_value = {
                    DOWNLOADER: service, "Fixture Transmission": SimpleNamespace(type="transmission"),
                }
                helper.return_value.get_service.return_value = service
                form = api.get(f"/api/v1/plugin/form/{plugin_id}")
                form.raise_for_status()
                form = form.json()["data"]
                fields = {field["props"]["model"]: field for field in form["conf"][0]["content"]}
                self.assertEqual(fields["rules"]["component"], "VTextarea")
                self.assertEqual(fields["downloaders"]["props"]["items"], [DOWNLOADER])
                self.assertTrue(fields["downloaders"]["props"]["multiple"])
                self.assertFalse(form["model"]["enabled"])
                self.assertFalse(form["model"]["replace_existing"])

                config = dict(form["model"], enabled=True, downloaders=[DOWNLOADER])
                updated = api.put(f"/api/v1/plugin/{plugin_id}", json=config)
                updated.raise_for_status()
                self.assertTrue(updated.json()["success"])
                self.assertTrue(manager.running_plugins[plugin_id].get_state())
                handler_ids = eventmanager.broadcast_handler_ids(EventType.DownloadAdded)
                ours = [hid for hid in handler_ids if "qbcategoryrules" in hid.casefold()]
                self.assertEqual(len(ours), 1)
                event = DownloadAddedContractData.model_validate(download_payload("音乐"))
                for _ in range(2):
                    eventmanager.send_event_strict(EventType.DownloadAdded, event, handler_id=ours[0])
                self.assertEqual(qb.created, ["音乐"])
                self.assertEqual(qb.assigned, [(TORRENT_HASH, "音乐")])
                self.assertEqual(qb.torrent["save_path"], "/data/incoming")
                self.assertEqual(qb.torrent["tags"], "keep-this-tag")
