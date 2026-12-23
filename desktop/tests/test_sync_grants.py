"""Cross-computer sign-in grants from disposable real account stores."""

import json
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.git_sync import grants
from flowpilot_desktop.workspace_library import WorkspaceLibrary
from tests.test_core import seed_data


TARGET = ("example/team", "project")


class SignInGrantTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / "original.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.store = self.library.accounts(self.home)
        self.owner = self.store.bootstrap("founder", "owner password", "owner@example.com")

    def denied(self, payload, username, password, target=TARGET):
        with self.assertRaises(WorkspaceError) as caught:
            grants.verify_login(payload, *target, username, password)
        self.assertEqual(caught.exception.code, "authentication_required")

    def test_deterministic_scoped_verifier_without_local_account_material(self):
        self.store.save_profile(self.owner, display_name="Owner Name")
        record = self.store._read().records["founder"]
        payload = grants.build_directory(self.store, *TARGET)
        self.assertTrue(payload)
        self.assertEqual(payload, grants.build_directory(self.store, "Example/TEAM", "project"))
        for private in ("founder", "Owner Name", "owner@example.com", "owner password",
                        record["stamp"], record["hash"], self.store.identity(self.owner, "").identity):
            self.assertNotIn(private.encode(), payload)
        actor = grants.verify_login(payload, *TARGET, "  FOUNDER ", "owner password")
        self.assertEqual((actor.username, actor.role), ("founder", "admin"))
        self.assertRegex(actor.revision, r"^[0-9a-f]{64}$")
        self.assertEqual(actor, grants.current_grant(payload, *TARGET, "founder"))
        with self.assertRaises(FrozenInstanceError):
            actor.role = "viewer"
        for user, password in (("founder", "other password"), ("founder", "short"),
                               ("unknown", "owner password"), ("?", "owner password")):
            self.denied(payload, user, password)
        self.assertIsNone(grants.current_grant(payload, *TARGET, "unknown"))
        for target in (("other/team", "project"), ("example/team", "Project")):
            with self.assertRaises(WorkspaceError):
                grants.verify_login(payload, *target, "founder", "owner password")

    def test_grant_changes_only_for_its_login_and_cannot_be_promoted_or_rebound(self):
        self.store.save_account(self.owner, "guest", "viewer", "guest password")
        payload = grants.build_directory(self.store, *TARGET)
        guest = grants.verify_login(payload, *TARGET, "guest", "guest password")
        self.assertEqual(guest.role, "viewer")
        promoted = payload.replace(b'"viewer"', b'"admin"')
        self.denied(promoted, "guest", "guest password")
        self.assertNotEqual(guest.revision, grants.current_grant(promoted, *TARGET, "guest").revision)
        self.store.save_account(self.owner, "other", "editor", "other password")
        updated = grants.build_directory(self.store, *TARGET)
        self.assertEqual(guest, grants.current_grant(updated, *TARGET, "guest"))
        entries = json.loads(updated)["entries"]
        for row in entries.values():
            if row["role"] == "editor":
                row.update(next(item for item in entries.values() if item["role"] == "viewer"))
        swapped = {**json.loads(updated), "entries": entries}
        self.denied(json.dumps(swapped).encode(), "other", "guest password")
        self.store.save_account(self.owner, "guest", "editor")
        edited = grants.build_directory(self.store, *TARGET)
        editor = grants.verify_login(edited, *TARGET, "guest", "guest password")
        self.assertEqual(editor.role, "editor")
        self.assertNotEqual(guest.revision, editor.revision)
        self.store.remove_account(self.owner, "guest")
        self.assertIsNone(grants.current_grant(grants.build_directory(self.store, *TARGET), *TARGET, "guest"))
        revoked = grants.empty_directory(*TARGET)
        self.denied(revoked, "founder", "owner password")
        self.assertIsNone(grants.current_grant(revoked, *TARGET, "founder"))

    def test_linked_owner_uses_the_destination_password_and_rotates_independently(self):
        path, linked = self.library.create_for("Office", self.home, self.owner)
        store = self.library.accounts(path)
        original = grants.build_directory(store, *TARGET)
        before = grants.verify_login(original, *TARGET, "founder", "owner password")
        home = grants.build_directory(self.store, *TARGET)
        store.save_profile(linked, current_password="owner password", new_password="office password")
        changed = grants.build_directory(store, *TARGET)
        self.denied(changed, "founder", "owner password")
        new = grants.verify_login(changed, *TARGET, "founder", "office password")
        self.assertNotEqual(before.revision, new.revision)
        self.assertEqual(home, grants.build_directory(self.store, *TARGET))

    def test_unresolvable_link_loses_access_without_exposing_the_linked_account(self):
        path, linked = self.library.create_for("Linked", self.home, self.owner)
        store = self.library.accounts(path)
        store.save_account(linked, "guest", "viewer", "guest password")
        self.store.path.rename(self.store.path.with_suffix(".unavailable"))
        payload = grants.build_directory(store, *TARGET)
        self.denied(payload, "founder", "owner password")
        self.assertEqual(grants.verify_login(payload, *TARGET, "guest", "guest password").role, "viewer")

    def test_group_policy_blocks_screen_only_and_revokes_old_grant_generations(self):
        self.store.save_account(self.owner, "member", "admin", "member password")
        actor = self.store.authenticate("member", "member password")
        service = SuperuserService(self.library, self.home, self.owner, "owner password")
        group = service.save_group(None, "Team", {self.store.identity(actor, "")})
        workspace = service.directory().workspaces[0]
        versions = []
        for level in ("write", "view", "write"):
            service.set_group_policy(workspace, service.group_policy(workspace), {group.id: level})
            payload = grants.build_directory(self.store, *TARGET)
            if level == "view":
                self.denied(payload, "member", "member password")
            else:
                grant = grants.verify_login(payload, *TARGET, "member", "member password")
                self.assertEqual(grant.role, "editor")
                versions.append(grant.revision)
        self.assertNotEqual(*versions)
        service.save_group(group, "Team", set())
        self.denied(grants.build_directory(self.store, *TARGET), "member", "member password")

    def test_disabled_accounts_are_omitted_and_replicas_cannot_publish(self):
        self.store.save_account(self.owner, "guest", "viewer", "guest password")
        with self.store._locked_data() as data:
            self.store._set_local_access(data.records["guest"], False)
            self.store._write(data)
        self.denied(grants.build_directory(self.store, *TARGET), "guest", "guest password")
        path, _ = self.library.create("Remote", "admin", "example password")
        replica = self.library.accounts(path)
        replica.path.write_text(json.dumps({
            "version": 5, "repository": TARGET[0], "key": TARGET[1], "accounts": {},
        }), encoding="utf-8")
        with self.assertRaises(WorkspaceError) as rejected:
            grants.build_directory(replica, *TARGET)
        self.assertEqual(rejected.exception.status, 403)

    def test_strict_bounded_schema_rejects_unknown_duplicate_or_malformed_fields(self):
        payload = grants.build_directory(self.store, *TARGET)
        document = json.loads(payload)
        prefix = b'{"version":1,'
        for invalid in (b"", b"[]", b"\xff", b" " * (256 * 1024) + payload, b"[" * 10000,
                        prefix + payload[1:], json.dumps({**document, "version": True}).encode(),
                        json.dumps({**document, "extra": 0}).encode(),
                        json.dumps({**document, "entries": {"x": {}}}).encode(),
                        payload.replace(b'"admin"', b'"view"'), payload.replace(b'"admin"', b'[]'),
                        payload.replace(b'"proof":', b'"proof":"bad","other":'),
                        payload.replace(b'"salt":"', b'"salt":"00')):
            with self.assertRaises(WorkspaceError) as failure:
                grants.current_grant(invalid, *TARGET, "nobody")
            self.assertEqual(failure.exception.code, "invalid_signins")
        with patch.object(grants, "MAX_SIGNIN_BYTES", 10):
            with self.assertRaises(WorkspaceError):
                grants.build_directory(self.store, *TARGET)
