import unittest
from unittest.mock import patch

from flowpilot_desktop.remember_sign_in import RememberedSignIn


class _MemoryVault:
    def __init__(self):
        self.entries = {}

    def load(self, target):
        return self.entries.get(target)

    def save(self, target, username, password):
        self.entries[target] = username, password

    def forget(self, target):
        self.entries.pop(target, None)


class RememberedSignInTests(unittest.TestCase):
    def test_stable_scopes_isolate_destinations_and_applications(self):
        vault = _MemoryVault()
        credentials = RememberedSignIn("FlowPilot", backend=vault)
        reopened = RememberedSignIn("FlowPilot", backend=vault)
        other_app = RememberedSignIn("Other app", backend=vault)
        workspace = "local:" + "private-workspace-directory/" * 200
        lan_host = "lan:" + "a" * 64

        credentials.save(workspace, "local-user", "local-password")
        credentials.save(lan_host, "lan-user", "lan-password")

        self.assertEqual(reopened.load(workspace), ("local-user", "local-password"))
        self.assertEqual(reopened.load(lan_host), ("lan-user", "lan-password"))
        self.assertIsNone(other_app.load(workspace))
        for target in vault.entries:
            self.assertLess(len(target), 160)
            self.assertNotIn("private-workspace-directory", target)

    def test_replace_then_forget_leaves_other_scope_intact(self):
        credentials = RememberedSignIn("FlowPilot", backend=_MemoryVault())
        self.assertTrue(credentials.available)
        self.assertIsNone(credentials.load("first"))
        credentials.save("first", "original-user", "original-password")
        credentials.save("second", "other-user", "other-password")
        credentials.save("first", "new-user", "new-password")
        self.assertEqual(credentials.load("first"), ("new-user", "new-password"))
        credentials.forget("first")
        credentials.forget("first")
        self.assertIsNone(credentials.load("first"))
        self.assertEqual(credentials.load("second"), ("other-user", "other-password"))

    def test_no_vault_skips_read_and_delete_without_creating_fallback(self):
        with patch("flowpilot_desktop.remember_sign_in.sys.platform", "linux"):
            credentials = RememberedSignIn("FlowPilot")

        self.assertFalse(credentials.available)
        self.assertIsNone(credentials.load("workspace"))
        credentials.forget("workspace")
        with self.assertRaises(OSError):
            credentials.save("workspace", "user", "password")
