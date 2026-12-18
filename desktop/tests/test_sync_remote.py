"""Exercise the GitHub file transport without network access or real credentials."""

import base64
import hashlib
import io
import json
import unittest
from http.client import HTTPSConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from flowpilot_desktop.git_sync import remote


_REPO = {"full_name": "Example/Team-Data", "private": True, "visibility": "private", "default_branch": "main"}
_PATH = "workspaces/team_2.flowpilot"
_DATA = b"project file\x00" * 65_537
_SHA = hashlib.sha1(b"blob %d\0" % len(_DATA) + _DATA).hexdigest()
_ENTRY = {"path": _PATH, "type": "blob", "mode": "100644", "sha": _SHA, "size": len(_DATA)}


class _Response(io.BytesIO):
    def __init__(self, body, status=200, **headers):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.status = status
        self.length = len(self.getvalue())
        self.headers = headers

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


class GitHubRemoteTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / "workspace.flowpilot"
        self.file.write_bytes(_DATA)
        self.requests = []
        self.responses = []
        connection = patch.object(remote, "HTTPSConnection")
        self.https = connection.start()
        self.addCleanup(connection.stop)
        self.https.return_value.getresponse.side_effect = lambda: self.responses.pop(0)
        self.https.return_value.request.side_effect = self.request
        self.token = Mock(return_value="test-credential")
        self.client = remote.GitHubRemote("example/Team-Data", "team_2", self.token)

    def request(self, method, url, body=None, headers=None):
        if body is not None and not isinstance(body, bytes):
            body = b"".join(body)
        self.assertEqual(headers["Authorization"], "Bearer test-credential")
        self.requests.append((method, url, body, dict(headers)))

    def test_invalid_names_and_sha_never_access_credentials(self):
        for slug in ("a/b/../c", "a/..", "../b", "https://github.com/a/b", "a/b?c", "a/b#branch",
                     "a/b.git", "-a/b", "a-/b"):
            with self.subTest(slug=slug), self.assertRaises(ValueError):
                remote.validate_target(slug, "valid_key")
            with self.subTest(slug=slug), self.assertRaises(remote.RemoteError):
                remote.GitHubRemote(slug, "valid_key", self.token)
        for key in ("", "../token", "a/b", "name.flowpilot", "a\n", "a" * 65):
            with self.subTest(key=key), self.assertRaises(remote.RemoteError):
                remote.GitHubRemote("org/team", key, self.token)
        with self.assertRaises(remote.RemoteError):
            self.client.fetch("../a", self.file)
        with self.assertRaises(remote.RemoteError):
            self.client.push(self.file, "xyz")
        self.token.assert_not_called()
        self.https.assert_not_called()

    def test_head_uses_metadata_and_conditional_tree_request(self):
        self.responses.extend([_Response(_REPO),
                               _Response({"tree": [_ENTRY], "truncated": False}, ETag='"stable"'),
                               _Response(_REPO), _Response(b"", 304)])
        self.assertEqual(self.client.head(), _SHA)
        self.assertEqual(self.client.head(), _SHA)
        self.assertEqual(self.https.call_args.args[0], "api.github.com")
        self.assertGreater(self.https.call_args.kwargs["timeout"], 0)
        self.assertEqual(self.requests[1][1], "/repos/example/Team-Data/git/trees/main?recursive=1")
        self.assertEqual(self.requests[-1][3]["If-None-Match"], '"stable"')
        self.assertEqual(self.token.call_count, 2)

    def test_empty_repo_and_missing_file_are_distinct_from_failures(self):
        for response in (_Response({"tree": [], "truncated": False}),
                         _Response({"message": "Git Repository is empty."}, 409)):
            self.responses.extend([_Response(_REPO), response])
            self.assertIsNone(self.client.head())
        for response in (_Response({}, 404), _Response({}, 409), _Response({"truncated": True, "tree": []}),
                         _Response({"tree": [{**_ENTRY, "mode": "120000"}], "truncated": False}),
                         _Response({"tree": [{**_ENTRY, "sha": "bad"}], "truncated": False})):
            self.responses.extend([_Response(_REPO), response])
            with self.assertRaises(remote.RemoteError):
                self.client.head()

    def test_recheck_private_repository_before_each_upload_including_after_success(self):
        self.responses.extend([_Response(_REPO), _Response({"content": _ENTRY}, 201)])
        self.assertEqual(self.client.push(self.file, None), _SHA)
        for overrides in ({"private": False}, {"visibility": "public"}, {"visibility": "internal"},
                          {"private": "true"}, {"full_name": "someone/else"}):
            self.responses.append(_Response({**_REPO, **overrides}))
            with self.assertRaises(remote.RemoteError):
                self.client.push(self.file, _SHA)
        self.assertEqual(sum(m == "PUT" for m, *_ in self.requests), 1)

    def test_create_and_replace_round_trip_with_expected_blob_sha(self):
        for base in (None, "c" * 40):
            self.responses.extend([_Response(_REPO), _Response({"content": _ENTRY}, 200 if base else 201)])
            self.assertEqual(self.client.push(self.file, base), _SHA)
            method, url, body, headers = self.requests[-1]
            self.assertEqual((method, url), ("PUT", f"/repos/example/Team-Data/contents/{_PATH}"))
            self.assertEqual(int(headers["Content-Length"]), len(body))
            doc = json.loads(body)
            self.assertEqual(base64.b64decode(doc["content"], validate=True), _DATA)
            if base:
                self.assertEqual(doc["sha"], base)
            else:
                self.assertNotIn("sha", doc)
        self.responses.extend([_Response(_REPO), _Response({"content": {**_ENTRY, "sha": "d" * 40}})])
        with self.assertRaises(remote.RemoteError):
            self.client.push(self.file, _SHA)

    def test_http_client_streams_the_complete_package_with_a_fixed_length(self):
        # Exercise http.client's iterator framing and connection reuse with a fake socket.
        def reply(data):
            payload = json.dumps(data).encode()
            return io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(payload) + payload)

        socket = Mock()
        socket.makefile.side_effect = [reply(_REPO), reply({"content": _ENTRY})]
        with (patch.object(remote, "HTTPSConnection", HTTPSConnection),
              patch.object(HTTPSConnection, "connect", lambda conn: setattr(conn, "sock", socket))):
            self.assertEqual(self.client.push(self.file, None), _SHA)
        wire = b"".join(call.args[0] for call in socket.sendall.call_args_list)
        get, put, body = wire.split(b"\r\n\r\n")
        self.assertTrue(get.startswith(b"GET /repos/"))
        self.assertTrue(put.startswith(b"PUT /repos/"))
        self.assertNotIn(b"Transfer-Encoding:", put)
        self.assertIn(b"Content-Length: %d" % len(body), put)
        self.assertEqual(base64.b64decode(json.loads(body)["content"], validate=True), _DATA)

    def test_server_backoff_defers_new_requests(self):
        self.responses.extend([_Response({}, 429, **{"Retry-After": "60"}), _Response(_REPO),
                               _Response({"tree": [_ENTRY], "truncated": False})])
        with patch.object(remote, "time", return_value=1000) as now:
            with self.assertRaises(remote.RemoteError):
                self.client.head()
            now.return_value = 1059
            with self.assertRaises(remote.RemoteError):
                self.client.head()
            self.assertEqual(len(self.requests), 1)
            now.return_value = 1060
            self.assertEqual(self.client.head(), _SHA)

    def test_conflict_never_retries_without_the_expected_sha(self):
        for base, status in ((None, 422), ("a" * 40, 409)):
            self.responses.extend([_Response(_REPO), _Response({"message": "test-credential"}, status)])
            with self.assertRaises(remote.RemoteConflict) as caught:
                self.client.push(self.file, base)
            self.assertNotIn("test-credential", str(caught.exception))
        self.assertEqual(len(self.requests), 4)

    def test_fetch_reads_only_requested_blob_and_never_replaces_on_mismatch(self):
        self.file.write_bytes(b"existing")
        self.responses.extend([_Response(_REPO), _Response(b"incorrect")])
        with self.assertRaises(remote.RemoteError):
            self.client.fetch(_SHA, self.file)
        self.assertEqual(self.file.read_bytes(), b"existing")
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])
        self.responses.extend([_Response(_REPO), _Response(_DATA)])
        self.client.fetch(_SHA, self.file)
        self.assertEqual(self.file.read_bytes(), _DATA)
        self.assertTrue(self.requests[-1][1].endswith(f"/git/blobs/{_SHA}"))
        self.assertEqual(self.requests[-1][3]["Accept"], "application/vnd.github.raw+json")

    def test_size_limit_checked_before_upload_and_during_download(self):
        with patch.object(remote, "MAX_PACKAGE_BYTES", 15):
            with self.assertRaises(remote.RemoteError):
                self.client.push(self.file, None)
            self.assertFalse(self.requests)
            response = _Response(_DATA)
            response.length = None
            self.responses.extend([_Response(_REPO), response])
            with self.assertRaises(remote.RemoteError):
                self.client.fetch(_SHA, self.file)
            self.assertEqual(self.file.read_bytes(), _DATA)

    def test_redirects_and_server_messages_do_not_expose_credentials(self):
        for status in (301, 302, 307, 308, 401, 403, 404, 503):
            self.responses.append(_Response({"message": "private details"}, status,
                                            Location="https://elsewhere.invalid"))
            with self.assertRaises(remote.RemoteError) as caught:
                self.client.push(self.file, None)
            self.assertNotIn("test-credential", str(caught.exception))
            self.assertNotIn("private details", str(caught.exception))
        self.assertEqual(len(self.requests), 8)
        self.assertTrue(all(method == "GET" for method, *_ in self.requests))

    def test_unavailable_or_invalid_token_and_timeout_are_sanitized(self):
        self.token.side_effect = ["", None, "invalid\r\nPrivate: x", OSError("private details")]
        for _ in range(4):
            with self.assertRaises(remote.RemoteError) as caught:
                self.client.head()
            self.assertNotIn("private details", str(caught.exception))
        self.assertFalse(self.requests)
        self.token.side_effect = None
        self.https.return_value.request.side_effect = TimeoutError("private details")
        with self.assertRaises(remote.RemoteError) as caught:
            self.client.head()
        self.assertNotIn("private details", str(caught.exception))
