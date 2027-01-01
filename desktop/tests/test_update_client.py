"""Check release discovery against a local HTTP server, without contacting GitHub."""

import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch

from flowpilot_desktop.updater import client


_PAGE = client._RELEASES + "/tag/"


class ReleaseCheckTests(unittest.TestCase):
    def setUp(self):
        test = self
        self.status, self.location, self.requests = 302, _PAGE + "v0.10.0", []

        class Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):  # noqa: N802 -- Standard library handler name.
                test.requests.append((self.command, self.path))
                self.send_response(test.status)
                if test.location:
                    self.send_header("Location", test.location)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.enterContext(patch.object(client, "_RELEASES", f"http://127.0.0.1:{server.server_port}/releases"))

    def test_only_newer_numeric_versions_are_offered(self):
        self.assertEqual(client.check_update("0.9.9").version, "0.10.0")
        self.assertIsNone(client.check_update("0.10.0"))
        self.assertIsNone(client.check_update("1.0.0"))
        # One small request each. The redirect is read, never followed.
        self.assertEqual(self.requests, [("HEAD", "/releases/latest")] * 3)

    def test_unexpected_answers_are_rejected(self):
        for location in ("", "https://example.test/releases/tag/v9.0.0", _PAGE + "v9.0", _PAGE + "v9.0.0/../x",
                         _PAGE + "v9.0.0-beta", client._RELEASES):
            with self.subTest(location=location), self.assertRaises(client.UpdateError):
                self.location = location
                client.check_update("0.1.0")
        for status in (200, 404, 429):
            with self.subTest(status=status), self.assertRaises(client.UpdateError):
                self.status = status
                client.check_update("0.1.0")

    def test_offline_check_has_a_readable_error(self):
        with patch.object(client, "_RELEASES", "http://127.0.0.1:1/releases"), \
                self.assertRaisesRegex(client.UpdateError, "internet connection"):
            client.check_update("0.1.0")


if __name__ == "__main__":
    unittest.main()
