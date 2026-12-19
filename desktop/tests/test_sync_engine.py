"""Exercise multi-computer changes with real disk snapshots and a conditional test remote."""

import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.git_sync.engine import SyncEngine, SyncConfig
from flowpilot_desktop.git_sync.remote import RemoteConflict
from flowpilot_desktop.git_sync.snapshot import LocalAttachments
from tests.test_core import seed_data


class TestRemote:
    def __init__(self):
        self.data = {}
        self.latest = None
        self.uploads = 0

    def head(self):
        return self.latest

    def fetch(self, revision, destination):
        destination.write_bytes(self.data[revision])

    def push(self, source, expected):
        if expected != self.latest:
            raise RemoteConflict("Remote file changed.")
        self.uploads += 1
        content = source.read_bytes()
        self.latest = hashlib.sha256(content).hexdigest()
        self.data[self.latest] = content
        return self.latest


class SyncEngineTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.remote = TestRemote()
        self.config = SyncConfig("example/private", "work")
        self.a, self.b = self.machine("a"), self.machine("b", blank=True)

    def machine(self, name, blank=False):
        path = self.root / (name + ".json")
        data = seed_data()
        if blank:
            data.update(items=[], members=[], activity=[])
        path.write_text(json.dumps(data), encoding="utf-8")
        return SyncEngine(path, self.config, self.remote, self.root / name)

    def edit(self, client, title):
        repo = client.snapshot.repository
        data = repo.read()
        data["workspace"]["name"] = title
        repo.transact(data["revision"], lambda _: data)

    def test_upload_download_repeat_and_attachment_only_changes(self):
        progress = []
        self.assertEqual(self.a.run(progress.append).action, "uploaded")
        self.assertEqual(progress, [
            "Checking remote project…", "Checking local project and attachments…",
            "Uploading project and attachments…",
        ])
        progress.clear()
        self.assertEqual(self.b.run(progress.append).action, "downloaded")
        self.assertEqual(progress, [
            "Checking remote project…", "Checking local project and attachments…",
            "Downloading project and attachments…", "Verifying downloaded project…",
            "Applying downloaded project…",
        ])
        progress.clear()
        self.assertEqual(self.b.run(progress.append).action, "current")
        self.assertFalse(any(text.startswith(("Uploading", "Downloading")) for text in progress))
        with patch.object(self.a.snapshot, "capture", side_effect=AssertionError("Unnecessary export")):
            self.assertEqual(self.a.run().action, "current")
        self.assertEqual(self.remote.uploads, 1)
        a = LocalAttachments(self.a.snapshot.repository)
        b = LocalAttachments(self.b.snapshot.repository)
        entry = b.add("first", "test.txt", b"new attachment")
        self.assertEqual(self.b.run().action, "uploaded")
        self.assertEqual(self.a.run().action, "downloaded")
        self.assertEqual(a.download("first", entry["id"])[1], b"new attachment")
        a.remove("first", entry["id"])
        self.a.run()
        self.b.run()
        self.assertFalse(b.list("first"))
        self.assertEqual(self.remote.uploads, 3)

    def test_concurrent_changes_require_explicit_decision_and_a_current_version(self):
        self.a.run()
        self.b.run()
        self.edit(self.a, "Remote edit")
        self.edit(self.b, "My edit")
        self.a.run()
        conflict = self.b.run()
        self.assertEqual(conflict.action, "conflict")
        self.assertEqual(self.b.snapshot.repository.read()["workspace"]["name"], "My edit")
        self.edit(self.a, "Another edit")
        self.a.run()
        with self.assertRaises(WorkspaceError):
            self.b.run(resolution="local", reviewed=conflict.conflict)
        pair = self.b.run().conflict
        self.assertEqual(self.b.run(resolution="remote", reviewed=pair).action, "downloaded")
        self.assertEqual(self.b.snapshot.repository.read()["workspace"]["name"], "Another edit")
        self.assertTrue(any(self.b.snapshot.backups.iterdir()))

    def test_first_contact_never_overwrites_populated_destination_and_retries_offline_edit(self):
        self.a.run()
        c = self.machine("c")
        self.edit(c, "Local C")
        conflict = c.run()
        self.assertEqual(conflict.action, "conflict")
        self.assertEqual(c.run(resolution="local", reviewed=conflict.conflict).action, "uploaded")
        self.assertEqual(self.a.run().action, "downloaded")
        self.edit(self.a, "Offline")
        with patch.object(self.remote, "push", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                self.a.run()
        restarted = SyncEngine(self.a.snapshot.path, self.config, self.remote, self.a.directory)
        self.assertEqual(restarted.run().action, "uploaded")
        self.assertEqual(c.run().action, "downloaded")
        self.assertEqual(c.snapshot.repository.read()["workspace"]["name"], "Offline")

    def test_missing_remote_and_inflight_local_edit(self):
        self.a.run()
        self.remote.latest = None
        conflict = self.a.run().conflict
        self.assertIsNotNone(conflict)
        self.assertEqual(self.a.run(resolution="local", reviewed=conflict).action, "uploaded")
        self.edit(self.a, "First change")
        original = self.remote.push

        def slow(source, expected):
            self.edit(self.a, "Second change")
            return original(source, expected)

        with patch.object(self.remote, "push", side_effect=slow):
            self.a.run()
        self.assertEqual(self.a.run().action, "uploaded")
        self.b.run()
        self.assertEqual(self.b.snapshot.repository.read()["workspace"]["name"], "Second change")

    def test_config_is_local_and_disabled_mode_never_contacts_remote(self):
        options = SyncConfig("example/private", "team", 10, False)
        options.save(self.root)
        self.assertEqual(SyncConfig.load(self.root), options)
        with self.assertRaises(ValueError):
            SyncConfig("example/private", "../bad")
        with patch.object(self.remote, "head", side_effect=AssertionError("disabled")):
            self.assertEqual(SyncEngine(self.a.snapshot.path, options, self.remote, self.root).run().action, "disabled")
