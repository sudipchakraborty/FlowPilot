"""Private profile persistence and session boundaries on disk and over pinned TLS."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

from flowpilot_desktop.collaboration import AccountStore, LanWorkspaceHost, LocalWorkspace, RemoteWorkspace
from flowpilot_desktop.collaboration.profile import MAX_AVATAR_BYTES
from flowpilot_desktop.collaboration.recovery import PasswordRecovery
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError


_SEED = Path(__file__).resolve().parents[2] / "data" / "seed.json"
_PASSWORD = "disposable-profile-password"
_NEW_PASSWORD = "changed-profile-password"
_ADDRESS = "viewer@example.test"


def _photo(side=32):
    # A full-size, high-entropy photo also exercises the separate LAN upload limit.
    image = QImage(side, side, QImage.Format.Format_ARGB32)
    image.bits()[:] = os.urandom(image.sizeInBytes())
    image.setText("Location", "private image metadata")
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(output, "PNG"):
        raise RuntimeError("PNG encoder unavailable")
    return bytes(output.data())


class ProfileServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repository = JsonWorkspaceRepository(self.root / "workspace.json", _SEED)
        self.accounts = AccountStore(self.root / "accounts.json")
        self.admin = self.accounts.bootstrap("admin", _PASSWORD)
        self.accounts.save_account(self.admin, "viewer", "viewer", _PASSWORD, email=_ADDRESS)
        self.viewer = self._local()

    def _local(self):
        return LocalWorkspace(self.repository, self.accounts, self.accounts.authenticate("viewer", _PASSWORD))

    def _start_host(self):
        host = LanWorkspaceHost(self.repository, self.accounts, self.root / "identity")
        host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        return lambda password=_PASSWORD: RemoteWorkspace.connect(
            "127.0.0.1", host.port, host.fingerprint, "viewer", password, timeout=8,
        )

    def test_viewer_can_edit_only_their_profile_without_changing_workspace_or_permissions(self):
        original = self.viewer.read()
        other = self._local()
        photo = _photo()
        account = self.viewer.save_profile(display_name="  María Chan  ", avatar_png=photo)
        self.assertEqual((account.username, account.role, account.display_name), ("viewer", "viewer", "María Chan"))
        self.assertEqual(other.read_profile().display_name, account.display_name)
        self.assertEqual(other.read_profile().email, _ADDRESS)
        self.assertEqual(self.accounts.resolve(self.admin).avatar_png, b"")
        image = QImage.fromData(account.avatar_png)
        self.assertEqual(image.pixel(0, 0), QImage.fromData(photo).pixel(0, 0))
        self.assertFalse(image.text("Location"))
        self.assertEqual(self._local().account.avatar_png, account.avatar_png)
        self.assertEqual(self.viewer.read(), original)
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            self.viewer.list_accounts()
        self.accounts.save_account(self.admin, "viewer", "editor")
        fresh = self._local()
        self.assertEqual(fresh.account.avatar_png, account.avatar_png)
        fresh.save_profile(display_name="", avatar_png=b"")
        self.assertEqual((self._local().account.display_name, fresh.account.avatar_png), ("", b""))

    def test_invalid_edits_and_wrong_current_password_are_atomic(self):
        before = self.accounts.path.read_bytes()
        cases = (
            {"display_name": "x" * 81}, {"display_name": "bad\nname"},
            {"avatar_png": b"broken"}, {"avatar_png": _photo(257)},
            {"avatar_png": b"x" * (MAX_AVATAR_BYTES + 1)},
            {"avatar_png": _photo()[:33]}, {"email": "bad-address", "current_password": _PASSWORD},
            {"new_password": _PASSWORD, "current_password": _PASSWORD},
            {"new_password": "short", "current_password": _PASSWORD},
            {"display_name": "Unauthorized", "email": ""},
            {"display_name": "Unauthorized", "new_password": _NEW_PASSWORD, "current_password": "wrong-password"},
        )
        for index, change in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(WorkspaceError):
                self.viewer.save_profile(**change)
        self.assertEqual(before, self.accounts.path.read_bytes())
        self.assertEqual(self.viewer.read_profile().email, _ADDRESS)
        legacy = LocalWorkspace(self.repository, AccountStore(self.root / "empty.json"))
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            legacy.save_profile(display_name="anonymous")

    def test_protected_email_and_password_changes_invalidate_recovery_codes(self):
        codes = []
        recovery = PasswordRecovery(self.accounts, lambda address, code: codes.append(code), clock=lambda: 100)
        recovery.request("viewer", _ADDRESS)
        replacement = "updated@example.test"
        self.viewer.save_profile(email=replacement, current_password=_PASSWORD)
        with self.assertRaises(WorkspaceError):
            recovery.reset("viewer", replacement, codes[0], _NEW_PASSWORD)
        recovery = PasswordRecovery(self.accounts, lambda address, code: codes.append(code), clock=lambda: 200)
        recovery.request("viewer", replacement)
        self.assertEqual(len(codes), 2)
        other = self._local()
        self.viewer.save_profile(new_password=_NEW_PASSWORD, current_password=_PASSWORD)
        with self.assertRaises(WorkspaceError):
            recovery.reset("viewer", replacement, codes[-1], _PASSWORD)
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            other.save_profile(display_name="Expired session")
        self.assertEqual(self.viewer.read_profile().email, replacement)
        self.assertNotIn(_NEW_PASSWORD, self.accounts.path.read_text(encoding="utf-8"))
        self.assertEqual(self.viewer.save_profile(email="", current_password=_NEW_PASSWORD).email, "")

    def test_pinned_lan_refreshes_own_token_only_and_preserves_profile_on_new_login(self):
        connect = self._start_host()
        original, other = connect(), connect()
        self.assertEqual(original.account.email, "")
        self.assertEqual(original.read_profile().email, _ADDRESS)
        for payload in ({"username": "admin"}, {"role": "admin"}, {"avatarPng": "%%%"}, {"email": ""}):
            with self.assertRaises(WorkspaceError):
                original._request("/profile/save", payload)
        result = original.save_profile(display_name="Sam", avatar_png=_photo(256), email="sam@example.test",
                                       current_password=_PASSWORD, new_password=_NEW_PASSWORD)
        self.assertIs(result, original.account)
        self.assertEqual((result.username, result.role), ("viewer", "viewer"))
        self.assertEqual(original.read_profile().email, "sam@example.test")
        self.assertEqual(original.read()["revision"], 0)
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            other.read()
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            self.viewer.read()
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            connect()
        fresh = connect(_NEW_PASSWORD)
        self.assertEqual(fresh.account.display_name, "Sam")
        self.assertEqual(fresh.account.avatar_png, result.avatar_png)
        self.assertEqual(fresh.save_profile(avatar_png=b"").avatar_png, b"")
        self.assertEqual(original.read_profile().avatar_png, b"")
        self.assertFalse(self.accounts.resolve(self.admin).display_name)

    def _overlap_password_change_with_poll(self, session):
        saved, resume = Event(), Event()
        write = self.accounts.save_profile

        def pause_after_commit(*args, **kwargs):
            account = write(*args, **kwargs)
            saved.set()
            if not resume.wait(5):
                raise RuntimeError("Timed out waiting for overlapping poll")
            return account

        with patch.object(self.accounts, "save_profile", pause_after_commit), ThreadPoolExecutor(2) as pool:
            update = pool.submit(session.save_profile, current_password=_PASSWORD, new_password=_NEW_PASSWORD)
            try:
                self.assertTrue(saved.wait(5))
                poll = pool.submit(session.read)
                with self.assertRaises(TimeoutError):
                    poll.result(timeout=0.2)
            finally:
                resume.set()
            self.assertEqual(update.result().username, "viewer")
            self.assertEqual(poll.result()["revision"], 0)

    def test_local_poll_never_sees_half_rotated_session(self):
        self._overlap_password_change_with_poll(self.viewer)

    def test_lan_poll_never_sees_half_rotated_session(self):
        self._overlap_password_change_with_poll(self._start_host()())
