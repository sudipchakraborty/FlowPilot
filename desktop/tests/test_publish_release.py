"""Exercise the installer publisher against an in-memory GitHub release API."""

import hashlib
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from windows import publish_release as publisher


class _GitHub:
    def __init__(self, releases=()):
        self.releases = list(releases)
        self.calls = []
        self.assets = {}
        self.damage = False

    def __call__(self, token, method, url, data=None, **_options):
        self.calls.append((method, url.partition("?")[0].rpartition("/")[2]))
        if method == "GET":
            return self.releases
        if method == "POST" and "/assets?" in url:
            name = url.partition("name=")[2]
            self.assets[name] = data
            digest = hashlib.sha256(b"damaged" if self.damage else data).hexdigest()
            return {"name": name, "size": len(data), "digest": f"sha256:{digest}"}
        if method == "POST":
            self.created = json.loads(data)
            return {"id": 7}
        if method == "PATCH":
            self.final = json.loads(data)
        return None


class PublishReleaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.installer = self.root / publisher.INSTALLER
        self.installer.write_bytes(b"installer content")
        self.enterContext(patch("builtins.print"))

    def publish(self, github):
        with patch.object(publisher, "_call", github):
            return publisher.publish("example", self.installer, "Notes", "0.2.0")

    def test_notes_contain_only_the_requested_version_and_are_required(self):
        changelog = self.root / "CHANGELOG.md"
        changelog.write_text("# New\n\n## 0.2.1\n\n- Later\n\n## 0.2.0\n\n- Current\n\n## 0.1.5\n\n- Old\n", "utf-8")
        notes = publisher.release_notes(changelog, "0.2.0")
        self.assertIn("- Current", notes)
        self.assertNotIn("Later", notes)
        self.assertNotIn("Old", notes)
        with self.assertRaisesRegex(publisher.PublishError, "0.3.0"):
            publisher.release_notes(changelog, "0.3.0")

    def test_uploads_verified_files_to_a_draft_before_making_it_latest(self):
        github = _GitHub()
        digest = self.publish(github)
        self.assertTrue(github.created["draft"])
        self.assertEqual((github.created["tag_name"], github.created["body"]), ("v0.2.0", "Notes"))
        self.assertEqual(github.assets["FlowPilot-Setup.msi"], b"installer content")
        self.assertTrue(github.assets["FlowPilot-Setup.msi.sha256"].startswith(digest.encode()))
        self.assertEqual(github.calls[-1], ("PATCH", "7"))
        self.assertEqual(github.final, {"draft": False, "make_latest": "true"})

    def test_damaged_upload_stays_hidden(self):
        github = _GitHub()
        github.damage = True
        with self.assertRaisesRegex(publisher.PublishError, "not published"):
            self.publish(github)
        self.assertNotIn("PATCH", [method for method, _ in github.calls])

    def test_replaces_only_an_unpublished_draft_of_the_same_version(self):
        github = _GitHub([{"tag_name": "v0.2.0", "draft": True, "id": 3}, {"tag_name": "v0.1.5", "draft": False, "id": 2}])
        self.publish(github)
        self.assertEqual([call for call in github.calls if call[0] == "DELETE"], [("DELETE", "3")])
        github = _GitHub([{"tag_name": "v0.2.0", "draft": False, "id": 3}])
        with self.assertRaisesRegex(publisher.PublishError, "already published"):
            self.publish(github)
        self.assertEqual(github.calls, [("GET", "releases")])

    def test_rejects_uncommitted_unpushed_and_outdated_builds(self):
        with patch.object(publisher, "_git", side_effect=[" M file.py"]):
            with self.assertRaisesRegex(publisher.PublishError, "not clean"):
                publisher.check_source(self.installer)
        with patch.object(publisher, "_git", side_effect=["", "a" * 40, "b" * 40 + "\trefs/heads/main"]):
            with self.assertRaisesRegex(publisher.PublishError, "Push"):
                publisher.check_source(self.installer)
        os.utime(self.installer, (0, 0))
        with patch.object(publisher, "_git", side_effect=["", "a" * 40, "a" * 40 + "\trefs/heads/main"]):
            with self.assertRaisesRegex(publisher.PublishError, "older"):
                publisher.check_source(self.installer)

    def test_confirms_the_emailed_link_returns_the_same_installer(self):
        digest = hashlib.sha256(b"installer content").hexdigest()
        with patch.object(publisher, "urlopen", side_effect=lambda *_a, **_k: io.BytesIO(b"installer content")) as opened:
            publisher.confirm(digest)
            self.assertNotIn("Authorization", opened.call_args.args[0].headers)
            with self.assertRaisesRegex(publisher.PublishError, "download link"):
                publisher.confirm("0" * 64, attempts=1)
