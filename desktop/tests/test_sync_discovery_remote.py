"""! Exercise workspace discovery and sign-in file limits on simulated GitHub responses."""

import base64
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.git_sync import remote
from tests.test_sync_remote import _ENTRY, _REPO, _Response, _SHA


_BODY = b'{"version":1}'
_ID = hashlib.sha1(b"blob 13\0" + _BODY).hexdigest()
_SIGNIN = {**_ENTRY, "path": "workspaces/team_2.signin.json", "sha": _ID, "size": len(_BODY)}
_LIMIT = 256 * 1024


class DiscoveryTransportTests(unittest.TestCase):
    def setUp(self):
        connection = patch.object(remote, "HTTPSConnection")
        self.http = connection.start().return_value
        self.addCleanup(connection.stop)
        self.responses = []
        self.http.getresponse.side_effect = lambda: self.responses.pop(0)
        self.client = remote.GitHubRemote("example/Team-Data", "team_2", lambda: "fixture")

    def listing(self, *entries, **headers):
        self.responses.extend([_Response(_REPO), _Response({"tree": entries, "truncated": False}, **headers)])

    def test_one_tree_joins_signins_to_packages_and_keeps_legacy_workspaces(self):
        self.listing(_SIGNIN, {**_ENTRY, "path": "workspaces/other.flowpilot"}, _ENTRY,
                     {**_SIGNIN, "path": "workspaces/deleted.signin.json"},
                     {**_ENTRY, "path": "workspaces/bad.file.flowpilot"},
                     {**_ENTRY, "path": "workspaces/a/nested.flowpilot"},
                     {**_ENTRY, "path": "other/team_2.flowpilot"}, ETag='"stable"')
        self.assertEqual(self.client.catalog(), {"team_2": (_SHA, _ID), "other": (_SHA, None)})
        self.assertEqual(self.http.request.call_count, 2)
        self.responses.extend([_Response(_REPO), _Response(b"", 304)])
        self.assertEqual(self.client.head(), _SHA)
        self.assertEqual(self.http.request.call_args.kwargs["headers"]["If-None-Match"], '"stable"')

    def test_incomplete_or_untrusted_listing_cannot_supply_a_login(self):
        for reply in ({"truncated": True, "tree": [_ENTRY, _SIGNIN]}, {"tree": []}):
            self.responses.extend([_Response(_REPO), _Response(reply)])
            with self.assertRaises(remote.RemoteError):
                self.client.catalog()
        self.responses.append(_Response({**_REPO, "private": False}))
        with self.assertRaises(remote.RemoteError):
            self.client.catalog()
        self.responses.extend([_Response(_REPO), _Response({"message": "Git repository is empty."}, 409)])
        self.assertEqual(self.client.catalog(), {})

    def test_invalid_file_metadata_rejected_for_both_files(self):
        for change in ({"size": True}, {"size": 0}, {"sha": "bad"}, {"type": "commit"}, {"mode": "120000"}):
            for entries in (({**_ENTRY, **change}, _SIGNIN), (_ENTRY, {**_SIGNIN, **change})):
                self.listing(*entries)
                with self.subTest(entries=entries), self.assertRaises(remote.RemoteError):
                    self.client.catalog()
        for entries in ((_ENTRY, _SIGNIN, _SIGNIN), (_ENTRY, {**_SIGNIN, "size": _LIMIT + 1})):
            self.listing(*entries)
            with self.assertRaises(remote.RemoteError):
                self.client.catalog()

    def test_signin_reads_and_conditional_uploads_cannot_replace_the_project(self):
        signin = self.client.signins()
        self.listing(_ENTRY, _SIGNIN)
        self.assertEqual(signin.head(), _ID)
        self.listing(_ENTRY, _SIGNIN)
        self.assertEqual(self.client.head(), _SHA)
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "signin.json"
            self.responses.extend([_Response(_REPO), _Response(_BODY)])
            signin.fetch(_ID, file)
            self.assertEqual(file.read_bytes(), _BODY)
            uploads = []

            def capture(method, url, *, body, headers):
                if method == "PUT":
                    uploads.append((url, json.loads(b"".join(body))))

            self.http.request.side_effect = capture
            self.responses.extend([_Response(_REPO), _Response({"content": _SIGNIN})])
            self.assertEqual(signin.push(file, "c" * 40), _ID)
            url, payload = uploads[0]
            self.assertEqual(url, "/repos/example/Team-Data/contents/workspaces/team_2.signin.json")
            self.assertEqual(payload["sha"], "c" * 40)
            self.assertEqual(base64.b64decode(payload["content"]), _BODY)
            self.responses.extend([_Response(_REPO), _Response({}, 409)])
            with self.assertRaises(remote.RemoteConflict):
                signin.push(file, _ID)

    def test_signin_limit_applies_to_head_preflight_and_chunked_download(self):
        signin = self.client.signins()
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "signin.json"
            data = b"x" * (_LIMIT + 1)
            file.write_bytes(data)
            with self.assertRaises(remote.RemoteError):
                signin.push(file, None)
            self.http.request.assert_not_called()
            file.write_bytes(b"keep")
            self.listing({**_SIGNIN, "size": len(data)})
            with self.assertRaises(remote.RemoteError):
                signin.head()
            sha = hashlib.sha1(b"blob 262145\0" + data).hexdigest()
            for size in (len(data), None):
                response = _Response(data)
                response.length = size
                self.responses.extend([_Response(_REPO), response])
                with self.assertRaises(remote.RemoteError):
                    signin.fetch(sha, file)
                self.assertEqual(file.read_bytes(), b"keep")
                self.assertEqual(list(file.parent.iterdir()), [file])
