"""针对 Jellyfin HTTP 接口的本地传输测试。"""

from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
from pathlib import Path
from threading import Thread
import unittest
from unittest.mock import patch


# 传输模块只依赖标准库，无需初始化 MoviePilot 或读取服务配置。
plugin_path = Path("plugins.v3/jellyfinpathnotify/jellyfin_client.py")
client_file = (Path(__file__).resolve().parent / "../../.." / plugin_path).resolve()
if not client_file.is_file():
    client_file = Path("/app/app/plugins/jellyfinpathnotify/jellyfin_client.py")
spec = importlib.util.spec_from_file_location("jellyfin_client", client_file)
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


class RecordingHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.append((self.path, self.headers, json.loads(data)))
        self.send_response(self.server.reply_status)
        if self.server.redirect_to:
            self.send_header("Location", self.server.redirect_to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        # A 301/302 follower might switch POST to GET when following Location.
        self.server.received.append((self.path, self.headers, None))
        self.send_response(200)
        self.end_headers()


class JellyfinClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), RecordingHandler)
        thread = Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(cls.server.shutdown)
        cls.host = f"http://127.0.0.1:{cls.server.server_port}"

    def setUp(self):
        self.server.received = []
        self.server.redirect_to = None
        self.server.reply_status = 204
        self.apikey = "fixture-only-test-key"
        self.path = "/srv/media/Fixture Library/电视剧/测试 S01E01.mkv"

    def test_posts_jellyfin_paths_once_using_header_credentials(self):
        second = r"D:\Media\Music\track.flac"
        paths = (p for p in (self.path, second, self.path))
        self.assertIsNone(client.notify_paths(self.host + "/jf/", self.apikey, paths))
        self.assertEqual(len(self.server.received), 1)
        route, headers, data = self.server.received[0]
        self.assertEqual(route, "/jf/Library/Media/Updated")
        self.assertTrue(headers["Authorization"].startswith("MediaBrowser "))
        self.assertIn(f'Token="{self.apikey}"', headers["Authorization"])
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(data, {"Updates": [
            {"Path": self.path, "UpdateType": "Created"}, {"Path": second, "UpdateType": "Created"},
        ]})
        self.assertNotIn(self.apikey, route)
        self.assertNotIn(self.apikey, str(data))

    def test_accepts_success_responses_and_unschemed_host(self):
        for code in (200, 202, 204):
            with self.subTest(code=code):
                self.server.reply_status = code
                client.notify_paths(self.host.removeprefix("http://"), self.apikey, [self.path])
                self.assertEqual(self.server.received[-1][0], "/Library/Media/Updated")

    def test_redirects_are_rejected_without_forwarding_the_key(self):
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                self.server.received.clear()
                self.server.reply_status = code
                self.server.redirect_to = self.host + "/must-not-follow"
                with self.assertRaisesRegex(client.JellyfinNotifyError, str(code)):
                    client.notify_paths(self.host, self.apikey, [self.path])
                self.assertEqual([row[0] for row in self.server.received], ["/Library/Media/Updated"])

    def test_failures_report_only_the_status(self):
        for code in (400, 401, 404, 429, 503):
            with self.subTest(code=code):
                self.server.reply_status = code
                with self.assertRaises(client.JellyfinNotifyError) as caught:
                    client.notify_paths(self.host, self.apikey, [self.path])
                self.assertIn(str(code), str(caught.exception))
                self.assertNotIn(self.apikey, str(caught.exception))
                self.assertNotIn(self.path, str(caught.exception))

    def test_passes_timeout_and_sanitizes_transport_exceptions(self):
        for error in (TimeoutError("sensitive detail"), OSError("sensitive detail")):
            with self.subTest(error=type(error).__name__):
                with patch.object(client.http.client, "HTTPSConnection") as connection:
                    connection.return_value.getresponse.side_effect = error
                    with self.assertRaises(client.JellyfinNotifyError) as caught:
                        client.notify_paths("https://jellyfin.example:8443", self.apikey, [self.path], timeout=2)
                    connection.assert_called_once_with("jellyfin.example", 8443, timeout=2)
                    connection.return_value.close.assert_called_once()
                    self.assertNotIn("sensitive detail", str(caught.exception))
                    self.assertNotIn(self.apikey, str(caught.exception))

    def test_invalid_inputs_never_send_a_request(self):
        invalid = (
            ("ftp://127.0.0.1", self.apikey, [self.path], 5),
            ("http://user:pass@127.0.0.1", self.apikey, [self.path], 5),
            (self.host + "?api_key=private", self.apikey, [self.path], 5),
            ("http://127.0.0.1:bad", self.apikey, [self.path], 5),
            (self.host, 'broken"key', [self.path], 5),
            (self.host, "key\r\ninjected", [self.path], 5),
            (self.host, self.apikey, [], 5),
            (self.host, self.apikey, self.path, 5),
            (self.host, self.apikey, [self.path, "relative/file.mkv"], 5),
            (self.host, self.apikey, [self.path], float("inf")),
            (self.host, self.apikey, [self.path], 0),
        )
        for host, key, paths, timeout in invalid:
            with self.subTest(host=host, paths=paths, timeout=timeout):
                with self.assertRaises(ValueError):
                    client.notify_paths(host, key, paths, timeout)
        self.assertEqual(self.server.received, [])
