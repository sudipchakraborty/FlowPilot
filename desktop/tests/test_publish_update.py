"""Exercise the Windows publisher with a local bare remote and a disposable test key."""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from flowpilot_desktop.updater import client
from windows import publish_update as publisher


@unittest.skipUnless(shutil.which("git"), "Publishing requires Git")
class PublishTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.remote = root / "test repository.git"
        subprocess.run(["git", "init", "--bare", "--quiet", str(self.remote)], check=True)
        self.exe = root / "build.exe"
        self.exe.write_bytes(b"MZ\x00\x00binary\r\n")
        (root / "secret.json").write_text("must stay local", encoding="utf-8")
        self.enterContext(patch.object(publisher, "_REPOSITORY", self.remote.as_uri()))
        self.resources = self.enterContext(patch.object(publisher, "_check_resources"))
        self.vault = self.enterContext(patch.object(publisher, "RememberedSignIn"))
        key = Ed25519PrivateKey.generate()
        self.vault.return_value.load.return_value = ("test", base64.b64encode(key.private_bytes_raw()).decode())
        self.enterContext(patch.object(client, "PUBLIC_KEY", base64.b64encode(
            key.public_key().public_bytes_raw()).decode()))

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.remote)

    def test_dry_run_signs_without_contacting_remote_or_writing_any_refs(self):
        with patch.object(publisher, "_remote_head", side_effect=AssertionError("network access")):
            release, _ = publisher.prepare(self.exe)
        release.verify()
        self.assertEqual(release.sha256, hashlib.sha256(self.exe.read_bytes()).hexdigest())
        self.assertEqual(self.git("for-each-ref"), b"")
        self.vault.assert_called_once_with("FlowPilot release signing")
        self.vault.return_value.load.assert_called_once_with("sudipchakraborty/FlowPilot:desktop-updates")

    def test_publish_two_versions_and_verify_exact_trees_parentage_and_replay_protection(self):
        self.git("config", "uploadpack.allowFilter", "true")
        previous = None
        for version in ("0.1.9", "0.1.10"):
            with patch.object(publisher, "VERSION", version):
                self.exe.write_bytes(b"MZ\r\n\x00" + bytes(8192) + version.encode())
                release, head = publisher.prepare(self.exe, publish=True)
                self.assertEqual(self.git("rev-parse", "desktop-updates").decode().strip(), head)
                self.assertEqual(self.git("ls-tree", "--name-only", head).splitlines(),
                                 [b"FlowPilot.exe", b"manifest.json"])
                self.assertEqual(self.git("ls-tree", "--name-only", release.commit).splitlines(), [b"FlowPilot.exe"])
                self.assertEqual(self.git("rev-parse", head + "^").decode().strip(), release.commit)
                self.assertEqual(self.git("show", release.commit + ":FlowPilot.exe"), self.exe.read_bytes())
                self.assertEqual(self.git("show", head + ":FlowPilot.exe"), self.exe.read_bytes())
                actual = client.Release(**json.loads(self.git("show", head + ":manifest.json")))
                actual.verify()
                self.assertEqual(actual, release)
                if previous:
                    self.assertEqual(self.git("rev-parse", release.commit + "^").decode().strip(), previous)
                previous = head
        prior = self.git("show", head + ":manifest.json")
        for version in ("0.1.10", "0.1.9"):
            with patch.object(publisher, "VERSION", version), self.assertRaisesRegex(
                    publisher.PublishError, "must be newer"):
                publisher._check_previous(prior)
        with self.assertRaisesRegex(publisher.PublishError, "invalid or unsigned"):
            publisher._check_previous(prior.replace(b"0.1.10", b"0.1.0"))
        self.assertEqual(self.git("rev-parse", "desktop-updates").decode().strip(), previous)

    def test_bad_key_and_invalid_build_never_publish(self):
        for entry in (None, ("test", "secret-error-value"), ("test", base64.b64encode(bytes(32)).decode())):
            self.vault.return_value.load.return_value = entry
            with self.assertRaises(publisher.PublishError) as caught:
                publisher._sign({"version": "1.2.3", "size": 1, "commit": "a" * 40, "sha256": "b" * 64})
            self.assertNotIn("secret-error-value", str(caught.exception))
        with patch.object(client, "_MAX_EXECUTABLE", 4), self.assertRaises(publisher.PublishError):
            publisher.prepare(self.exe, publish=True)
        self.resources.side_effect = publisher.PublishError("wrong version")
        with self.assertRaisesRegex(publisher.PublishError, "wrong version"):
            publisher.prepare(self.exe, publish=True)
        self.assertEqual(self.git("for-each-ref"), b"")


@unittest.skipUnless(os.name == "nt", "Windows version resources")
class VersionResourceTests(unittest.TestCase):
    def test_reject_a_different_windows_executable(self):
        with self.assertRaises(publisher.PublishError):
            publisher._check_resources(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe")
