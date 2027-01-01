"""Two PCs, real account checks and workspace packages, no live GitHub or OS vault."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from flowpilot_desktop.collaboration.workspace import LocalWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.git_sync.engine import SyncConfig, SyncEngine, state_directory
from flowpilot_desktop.git_sync.snapshot import LocalAttachments, WorkspaceSnapshot
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data
from tests.test_sync_engine import TestRemote
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from flowpilot_desktop.connections import SignInDialog
from flowpilot_desktop.desktop_workspaces import DesktopWorkspaces
from flowpilot_desktop.notifications import NotificationService
from flowpilot_desktop.remember_sign_in import RememberedSignIn
from tests.test_sign_in_options import _MemoryStore


class Projects:
    def __init__(self):
        self.files = {}
        self.catalog_calls = 0

    def catalog(self):
        self.catalog_calls += 1
        return {key: (file.latest, file.signins().latest) for key, file in self.files.items() if file.latest}

    def __call__(self, repo, key, auth):
        if key not in self.files:
            file = self.files[key] = TestRemote()
            file.catalog = self.catalog
            file.signins = Mock(return_value=TestRemote())
            file.fetch = Mock(wraps=file.fetch)
        return self.files[key]


class SyncedOpenTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.root / "prefs"))
        env.start()
        self.addCleanup(env.stop)
        self.projects = Projects()
        self.repo = "example/team"
        self.seed = self.root / "seed.json"
        self.seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.pc = WorkspaceLibrary(self.root / "home.json", self.seed)
        self.pc.home.write_bytes(self.seed.read_bytes())
        self.pc.accounts(self.pc.home).bootstrap("admin", "home password")
        SyncConfig(self.repo, "home").save(state_directory(self.pc.home))
        self.source = WorkspaceLibrary(self.root / "office.json", self.seed)
        data = seed_data()
        data["workspace"]["name"] = "Studio"
        self.source.home.write_text(json.dumps(data), encoding="utf-8")
        self.store = self.source.accounts(self.source.home)
        self.owner = self.store.bootstrap("admin", "office password")
        self.store.save_account(self.owner, "reader", "viewer", "reader password")
        self.remote = self.projects(self.repo, "studio", None)
        self.source_repo = JsonWorkspaceRepository(self.source.home, None)
        self.file = LocalAttachments(self.source_repo).add("first", "a.txt", b"shared")
        self.source_engine = SyncEngine(self.source.home, SyncConfig(self.repo, "studio"), self.remote)

    def publish(self, enabled=True):
        from flowpilot_desktop.git_sync.publication import publish_signins
        self.source_engine.run()
        publish_signins(self.source_engine, self.store, enabled=enabled)

    def client(self):
        from flowpilot_desktop.git_sync.sign_in import SyncedSignIn
        return SyncedSignIn(self.pc, remote_factory=self.projects)

    def test_legacy_package_requires_authorized_publication(self):
        self.source_engine.run()
        with self.assertRaisesRegex(WorkspaceError, "original computer"):
            self.client().open("admin", "office password", self.repo, "studio")
        self.remote.fetch.assert_not_called()
        self.assertFalse(self.pc.has_children())

    def test_worker_publishes_only_by_consent_even_if_project_unchanged(self):
        from flowpilot_desktop.git_sync.controller import _sync
        from flowpilot_desktop.git_sync.grants import verify_login
        session = LocalWorkspace(self.source_repo, self.store, self.owner)
        def run():
            self.source_engine.config.save(self.source_engine.directory)
            result, error = _sync(self.source_engine, lambda _: None, session)
            self.assertFalse(error)
            return result
        self.assertEqual(run().action, "uploaded")
        signins = self.remote.signins()
        self.assertIsNone(signins.latest)
        self.source_engine.config = SyncConfig(self.repo, "studio", share_signins=True)
        self.assertEqual(run().action, "current")
        self.assertEqual(signins.uploads, 1)
        session.save_profile(current_password="office password", new_password="updated password")
        self.assertEqual(run().action, "current")
        self.assertEqual(signins.uploads, 2)
        self.assertEqual(self.remote.uploads, 1)
        verify_login(signins.data[signins.latest], self.repo, "studio", "admin", "updated password")
        self.source_engine.config = SyncConfig(self.repo, "studio")
        self.remote.latest = None
        self.assertTrue(run().conflict)
        with self.assertRaises(WorkspaceError):
            verify_login(signins.data[signins.latest], self.repo, "studio", "admin", "updated password")

    def test_login_verifies_before_download_then_restores_once_without_touching_home(self):
        self.publish()
        original = account_file(self.pc.home).read_bytes(), self.pc.home.read_bytes()
        client = self.client()
        with self.assertRaises(WorkspaceError) as failed:
            client.open("admin", "incorrect password")
        self.assertEqual(failed.exception.status, 401)
        self.remote.fetch.assert_not_called()
        self.assertFalse(self.pc.has_children())
        path, actor = client.open(" Admin ", "office password")
        self.assertEqual(actor.role, "admin")
        self.assertNotEqual(path, self.pc.home)
        self.assertEqual(original, (account_file(self.pc.home).read_bytes(), self.pc.home.read_bytes()))
        self.assertEqual(self.pc.accounts(path).resolve(actor), actor)
        self.assertEqual(json.loads(path.read_text())["workspace"]["name"], "Studio")
        files = LocalAttachments(JsonWorkspaceRepository(path, None))
        self.assertEqual(files.download("first", self.file["id"])[1], b"shared")
        self.assertEqual(SyncConfig.load(state_directory(path)), SyncConfig(self.repo, "studio"))
        self.assertEqual(client.open("admin", "office password")[0], path)
        self.assertEqual(len(list(self.pc._paths())), 2)
        self.assertEqual(self.remote.fetch.call_count, 1)
        self.assertEqual(self.remote.uploads, 1)
        with self.assertRaises(WorkspaceError):
            self.pc.authenticate("admin", "office password", preferred=path)
        self.assertEqual(self.pc.authenticate("admin", "home password", preferred=path)[0], self.pc.home)
        self.assertNotIn(b"password", account_file(path).read_bytes())
        self.assertNotIn(b'"hash"', account_file(path).read_bytes())

    def test_first_pc_without_an_account_and_non_admin_role(self):
        self.publish()
        self.pc = WorkspaceLibrary(self.root / "blank.json", self.seed)
        path, actor = self.client().open("reader", "reader password", self.repo)
        self.assertFalse(self.pc.home.exists())
        store = self.pc.accounts(path)
        session = LocalWorkspace(JsonWorkspaceRepository(path, None), store, actor)
        self.assertEqual(session.account.role, "viewer")
        self.assertEqual(session.read()["workspace"]["name"], "Studio")
        with self.assertRaises(WorkspaceError):
            session.save_account("reader", "admin")
        self.assertEqual(self.pc.personal_choices(path, actor), [(path, "Studio", True)])
        with self.assertRaises(WorkspaceError):
            store.authenticate("reader", "reader password")

    def test_stale_window_cannot_reenable_access_or_publish_without_consent(self):
        from flowpilot_desktop.git_sync.controller import _sync
        from flowpilot_desktop.git_sync.publication import owns_publication
        self.publish()
        session = LocalWorkspace(self.source_repo, self.store, self.owner)
        stale = SyncEngine(self.source.home, SyncConfig(self.repo, "studio", share_signins=True), self.remote)
        self.source_engine.config.save(self.source_engine.directory)
        self.assertFalse(_sync(self.source_engine, lambda _: None, session)[1])
        self.assertFalse(owns_publication(self.source_engine))
        before = self.remote.signins().latest
        result, error = _sync(stale, lambda _: None, session)
        self.assertIsNone(result)
        self.assertIn("settings changed", error)
        self.assertEqual(before, self.remote.signins().latest)
        self.assertFalse(owns_publication(self.source_engine))

    def test_opening_cached_project_requires_current_access_and_preserves_offline_edits(self):
        self.publish()
        client = self.client()
        path, actor = client.open("admin", "office password")
        repo = JsonWorkspaceRepository(path, None)
        repo.transact(repo.read()["revision"], lambda data: {**data, "workspace": {"name": "Offline"}})
        self.store.save_profile(self.owner, current_password="office password", new_password="next password")
        self.publish()
        with self.assertRaises(WorkspaceError):
            client.open("admin", "office password")
        new_path, new_actor = client.open("admin", "next password")
        self.assertEqual(new_path, path)
        self.assertEqual(repo.read()["workspace"]["name"], "Offline")
        with self.assertRaises(WorkspaceError):
            self.pc.accounts(path).resolve(actor)
        self.assertEqual(self.pc.accounts(path).resolve(new_actor), new_actor)
        with self.assertRaises(WorkspaceError):
            self.pc.accounts(path).save_profile(new_actor, display_name="Unrelated")
        self.assertEqual(self.remote.uploads, 1)

    def test_bad_package_or_late_revocation_never_publishes_workspace(self):
        self.publish()
        old = self.remote.data[self.remote.latest]
        self.remote.data[self.remote.latest] = b"not a package"
        with self.assertRaises(WorkspaceError):
            self.client().open("admin", "office password")
        self.assertFalse(self.pc.has_children())
        self.remote.data[self.remote.latest] = old
        def fetch(_, target):
            target.write_bytes(old)
            self.publish(False)
        self.remote.fetch.side_effect = fetch
        with self.assertRaises(WorkspaceError):
            self.client().open("admin", "office password")
        self.assertFalse(self.pc.has_children())

    def test_revoked_login_stops_queued_sync_and_remembered_access(self):
        self.publish()
        client = self.client()
        path, actor = client.open("reader", "reader password")
        store = self.pc.accounts(path)
        self.store.remove_account(self.owner, "reader")
        self.publish()
        with self.assertRaises(WorkspaceError):
            client.resume(path, "reader", "reader password")
        session = LocalWorkspace(JsonWorkspaceRepository(path, None), store, actor)
        engine = SyncEngine(path, SyncConfig(self.repo, "studio"), self.remote)
        from flowpilot_desktop.git_sync.controller import _sync
        result, error = _sync(engine, lambda _: None, session)
        self.assertIsNone(result)
        self.assertTrue(error)
        with self.assertRaises(WorkspaceError):
            session.read()

    def test_edits_return_to_original_without_changing_account_authority(self):
        from flowpilot_desktop.git_sync.controller import _sync
        self.publish()
        path, actor = self.client().open("admin", "office password")
        store = self.pc.accounts(path)
        engine = SyncEngine(path, SyncConfig.load(state_directory(path)), self.remote)
        session = LocalWorkspace(JsonWorkspaceRepository(path, None), store, actor)
        session.transact(session.read()["revision"], lambda data: {**data, "workspace": {"name": "Updated"}})
        result, error = _sync(engine, lambda _: None, session)
        self.assertFalse(error)
        self.assertEqual(result.action, "uploaded")
        self.assertEqual(self.source_engine.run().action, "downloaded")
        self.assertEqual(self.source_repo.read()["workspace"]["name"], "Updated")
        self.assertEqual(self.remote.signins().uploads, 1)
        self.assertEqual(self.store.authenticate("admin", "office password"), self.owner)

    def test_viewer_cannot_upload_another_sessions_pending_changes(self):
        from flowpilot_desktop.git_sync.controller import _sync
        self.publish()
        path, _ = self.client().open("admin", "office password")
        repo = JsonWorkspaceRepository(path, None)
        repo.transact(repo.read()["revision"], lambda data: {**data, "workspace": {"name": "Pending"}})
        _, viewer = self.client().open("reader", "reader password")
        session = LocalWorkspace(repo, self.pc.accounts(path), viewer)
        engine = SyncEngine(path, SyncConfig.load(state_directory(path)), self.remote)
        _sync(engine, lambda _: None, session)
        self.assertEqual(self.remote.uploads, 1)

    def test_same_name_workspace_does_not_replace_local_data(self):
        self.publish()
        local, _ = self.pc.create("Studio", "admin", "existing password")
        before = local.read_bytes()
        path, _ = self.client().open("admin", "office password")
        self.assertNotEqual(local, path)
        self.assertEqual(before, local.read_bytes())
        self.assertEqual(self.pc.authenticate("admin", "existing password", preferred=path)[0], local)
        self.assertEqual(WorkspaceSnapshot(path).capture(self.root / "mirror.flowpilot"),
                         WorkspaceSnapshot(self.source.home).capture(self.root / "origin.flowpilot"))

    def test_existing_independent_account_on_same_key_keeps_its_own_files(self):
        self.publish()
        SyncConfig(self.repo, "studio").save(state_directory(self.pc.home))
        original = account_file(self.pc.home).read_bytes(), self.pc.home.read_bytes()
        path, _ = self.client().open("admin", "office password")
        self.assertNotEqual(path, self.pc.home)
        self.assertEqual(original, (account_file(self.pc.home).read_bytes(), self.pc.home.read_bytes()))
        self.assertEqual(path, self.client().open("admin", "office password")[0])
        self.assertEqual(len(list(self.pc._paths())), 2)

    def test_authorized_source_is_not_recreated_locally(self):
        self.publish()
        SyncConfig(self.repo, "studio", share_signins=True).save(state_directory(self.source.home))
        self.pc = self.source
        with self.assertRaises(WorkspaceError):
            self.client().open("admin", "office password", self.repo, "studio")
        self.assertFalse(self.pc.has_children())

    def test_wrong_workspace_key_has_no_side_effects(self):
        self.publish()
        with self.assertRaisesRegex(WorkspaceError, "workspace key"):
            self.client().open("admin", "office password", self.repo, "wrong")
        self.remote.fetch.assert_not_called()
        self.assertFalse(self.pc.has_children())

    def test_missing_consent_settings_do_not_publish_from_old_job(self):
        from flowpilot_desktop.git_sync.controller import _sync
        self.source_engine.config = SyncConfig(self.repo, "studio", share_signins=True)
        session = LocalWorkspace(self.source_repo, self.store, self.owner)
        result, error = _sync(self.source_engine, lambda _: None, session)
        self.assertIsNone(result)
        self.assertIn("settings changed", error)
        self.assertIsNone(self.remote.signins().latest)

    def test_desktop_normal_login_falls_back_and_saved_session_stays_bound(self):
        self.publish()
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        vault = RememberedSignIn("Test", backend=_MemoryStore())
        def close(desktop):
            if desktop.window:
                desktop.window.close()
                desktop._resources.close()
                desktop.window = None
                app.processEvents()

        def launch():
            desktop = DesktopWorkspaces(
                self.pc, self.seed, remember=vault, synced=self.client(),
                settings_factory=lambda: QSettings(str(self.root / "app.ini"), QSettings.Format.IniFormat),
            )
            self.addCleanup(close, desktop)
            return desktop

        def enter(password):
            def submit(dialog):
                dialog.local_user.setText("admin")
                dialog.local_password.setText(password)
                dialog.local_memory.choice.setChecked(True)
                dialog.local_open.click()
                self.assertTrue(dialog.result(), dialog.local_feedback.text())
                return dialog.result()
            return submit
        with patch.object(NotificationService, "start"):
            first = launch()
            with patch.object(SignInDialog, "exec", enter("home password")):
                self.assertTrue(first.startup())
            self.assertEqual(first.window.workspace_path, self.pc.home)
            self.assertEqual(self.projects.catalog_calls, 0)
            with patch.object(SignInDialog, "exec", enter("office password")):
                first.switch_workspace()
            path = first.window.workspace_path
            self.assertNotEqual(path, self.pc.home)
            self.assertIn("Studio", first.window.snapshot["workspace"]["name"])
            close(first)
            with patch.object(SignInDialog, "exec", lambda _: self.fail("unexpected prompt")):
                resumed = launch()
                self.assertTrue(resumed.startup())
                self.assertEqual(resumed.window.workspace_path, path)
                close(resumed)
            self.publish(False)
            prompts = []
            with patch.object(SignInDialog, "exec", lambda dialog: prompts.append(dialog) or 0):
                self.assertFalse(launch().startup())
                self.assertEqual(len(prompts), 1)
