"""! Exercise per-host sign-in publishing with local accounts and a conditional in-memory remote."""

import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.core.json_file import write_json_atomically
from flowpilot_desktop.git_sync.engine import SyncConfig, SyncEngine
from flowpilot_desktop.git_sync.publication import owns_publication, publish_signins
from flowpilot_desktop.git_sync.grants import build_directory, empty_directory
from tests.test_sync_engine import TestRemote


class ProjectRemote(TestRemote):
    def __init__(self):
        super().__init__()
        self.directory = TestRemote()

    def signins(self):
        return self.directory


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = ProjectRemote()
        self.remote = self.project.directory
        self.config = SyncConfig("example/team-data", "office")
        self.engine = SyncEngine(self.root / "project.json", self.config, self.project, self.root)
        self.history = self.engine.state.with_suffix(".signins.json")
        self.store = AccountStore(self.root / "accounts.json")
        self.actor = self.store.bootstrap("manager", "sample.login")

    def publish(self, enabled=True):
        publish_signins(self.engine, self.store, enabled=enabled)

    def test_disabled_pc_does_not_access_or_claim_another_publishers_file(self):
        with patch.object(self.project, "signins", side_effect=AssertionError("Unexpected access")):
            self.publish(False)
        self.assertFalse(owns_publication(self.engine))
        self.assertFalse(self.history.exists())

    def test_only_new_signin_content_is_published_and_history_has_no_account_details(self):
        self.engine.state.write_bytes(b"existing project history")
        self.publish()
        first = self.remote.head()
        self.assertTrue(owns_publication(self.engine))
        self.assertEqual(self.remote.data[first], build_directory(self.store, "example/team-data", "office"))
        self.assertEqual(json.loads(self.history.read_text(encoding="utf-8")), {
            "head": first, "digest": hashlib.sha256(self.remote.data[first]).hexdigest(), "enabled": True,
        })
        self.publish()
        self.assertEqual(self.remote.uploads, 1)
        self.store.save_account(self.actor, "helper", "editor", "sample.editor")
        self.publish()
        self.assertNotEqual(self.remote.head(), first)
        self.assertEqual(self.remote.uploads, 2)
        self.assertEqual(self.project.uploads, 0)
        self.assertEqual(self.engine.state.read_bytes(), b"existing project history")

    def test_disabling_replaces_active_signins_once_and_owner_can_reenable(self):
        self.publish()
        original = self.remote.head()
        self.publish(False)
        self.assertEqual(self.remote.data[self.remote.head()], empty_directory("example/team-data", "office"))
        self.assertFalse(owns_publication(self.engine))
        with patch.object(self.project, "signins", side_effect=AssertionError("Unexpected access")):
            self.publish(False)
        self.assertEqual(self.remote.uploads, 2)
        self.publish()
        self.assertEqual(self.remote.head(), original)
        self.assertTrue(owns_publication(self.engine))

    def test_a_new_host_can_recover_only_byte_identical_nonempty_signins(self):
        self.publish()
        other = SyncEngine(self.root / "other.json", self.config, self.project, self.root / "other")
        other.directory.mkdir()
        different = AccountStore(self.root / "other-accounts.json")
        different.bootstrap("manager", "sample.different")
        with self.assertRaises(WorkspaceError):
            publish_signins(other, different, enabled=True)
        self.assertFalse(owns_publication(other))
        publish_signins(other, self.store, enabled=True)
        self.assertTrue(owns_publication(other))
        self.assertEqual(self.remote.uploads, 1)
        self.publish(False)
        other.state.with_suffix(".signins.json").unlink()
        for source in (self.store, AccountStore(self.root / "absent.json")):
            with self.assertRaises(WorkspaceError):
                publish_signins(other, source, enabled=True)
        self.assertFalse(owns_publication(other))
        self.assertEqual(self.remote.uploads, 2)

    def lose_confirmation(self, enabled=True):
        """! Allow the intent write, then lose the receipt after the remote accepted the PUT."""
        previous = self.remote.uploads

        def save(path, data):
            if self.remote.uploads > previous:
                raise OSError("private details")
            write_json_atomically(path, data)

        target = "flowpilot_desktop.git_sync.publication.write_json_atomically"
        with patch(target, side_effect=save), self.assertRaises(WorkspaceError) as caught:
            self.publish(enabled)
        self.assertEqual(self.remote.uploads, previous + 1)
        self.assertNotIn("private details", str(caught.exception))
        self.assertTrue(owns_publication(self.engine))

    def test_lost_confirmation_is_recovered_without_another_upload(self):
        self.lose_confirmation()
        self.publish()
        self.assertEqual(self.remote.uploads, 1)
        self.assertTrue(owns_publication(self.engine))

    def test_lost_initial_receipt_does_not_prevent_immediate_opt_out(self):
        self.lose_confirmation()
        self.publish(False)
        self.assertEqual(self.remote.data[self.remote.head()], empty_directory("example/team-data", "office"))
        self.assertFalse(owns_publication(self.engine))

    def test_retry_recognizes_an_accepted_tombstone_without_claiming_unrelated_empty_files(self):
        self.publish()
        self.lose_confirmation(False)
        self.publish(False)
        self.assertEqual(self.remote.uploads, 2)
        self.assertFalse(owns_publication(self.engine))
        self.publish()
        self.assertEqual(self.remote.uploads, 3)

    def test_pending_receipt_survives_a_password_change(self):
        self.store.save_account(self.actor, "helper", "editor", "sample.editor")
        self.lose_confirmation()
        self.store.save_account(self.actor, "helper", "editor", "sample.updated")
        self.publish()
        self.assertEqual(self.remote.uploads, 2)
        self.assertEqual(self.remote.data[self.remote.head()], build_directory(self.store, "example/team-data", "office"))

    def test_unknown_write_outcome_requires_proof_before_any_replacement(self):
        with patch.object(self.remote, "push", side_effect=OSError("offline")), self.assertRaises(WorkspaceError):
            self.publish()
        self.assertTrue(owns_publication(self.engine))
        self.remote.latest = "another-revision"
        self.remote.data[self.remote.latest] = b"unrelated directory"
        for enabled in (True, False):
            with self.assertRaises(WorkspaceError):
                self.publish(enabled)
        self.assertEqual(self.remote.uploads, 0)
        self.assertTrue(owns_publication(self.engine))

    def test_canceled_first_write_never_creates_a_tombstone(self):
        with patch.object(self.remote, "push", side_effect=OSError("offline")), self.assertRaises(WorkspaceError):
            self.publish()
        self.publish(False)
        self.assertFalse(owns_publication(self.engine))
        self.assertEqual(self.remote.uploads, 0)

    def test_failure_to_persist_an_intent_blocks_the_upload(self):
        target = "flowpilot_desktop.git_sync.publication.write_json_atomically"
        with patch(target, side_effect=OSError("disk full")), self.assertRaises(WorkspaceError):
            self.publish()
        self.assertEqual(self.remote.uploads, 0)

    def test_missing_or_replaced_remote_is_never_silently_recreated_or_cleared(self):
        self.publish()
        prior = self.history.read_bytes()
        self.remote.data["someone-else"] = b"unfamiliar sign-in directory"
        for revision in (None, "someone-else"):
            self.remote.latest = revision
            for enabled in (True, False):
                with self.subTest(head=revision, enabled=enabled), self.assertRaises(WorkspaceError):
                    self.publish(enabled)
                self.assertEqual(self.history.read_bytes(), prior)
                self.assertEqual(self.remote.head(), revision)
        self.assertEqual(self.remote.uploads, 1)

    def test_competing_update_after_head_check_cannot_be_overwritten(self):
        self.publish()
        prior = self.history.read_bytes()
        self.store.save_account(self.actor, "helper", "editor", "sample.editor")
        push = self.remote.push

        def concurrent_edit(source, expected):
            self.remote.latest = "another-revision"
            return push(source, expected)

        with patch.object(self.remote, "push", side_effect=concurrent_edit), self.assertRaises(WorkspaceError):
            self.publish()
        self.assertEqual(self.remote.head(), "another-revision")
        self.assertEqual(self.history.read_bytes(), prior)

    def test_corrupt_state_blocks_both_retargeting_and_publication(self):
        for text in ("{", "[]", '{"enabled":false}', '{"enabled":1,"head":"bad","digest":null}'):
            self.history.write_text(text, encoding="utf-8")
            with self.assertRaises(WorkspaceError):
                owns_publication(self.engine)
            with self.assertRaises(WorkspaceError):
                self.publish()
        self.assertEqual(self.remote.uploads, 0)
