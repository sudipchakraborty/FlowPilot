"""Test signed app updates with disposable keys, packages and helper processes."""

import base64
from contextlib import ExitStack
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from flowpilot_desktop.updater import client, install


class _Response(io.BytesIO):
    status = 200


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.enterContext(patch.object(client, "PUBLIC_KEY", base64.b64encode(
            self.private.public_key().public_bytes_raw()).decode("ascii")))
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.payload = b"MZ" + bytes(1000)
        self.release = self._signed_release(self.payload)

    def _signed_release(self, payload, **changes):
        values = {"version": "0.1.10", "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest(),
                  "commit": "af" * 20, **changes}
        signature = self.private.sign(json.dumps(values, sort_keys=True, separators=(",", ":")).encode("ascii"))
        return client.Release(**values, signature=base64.b64encode(signature).decode("ascii"))

    def _manifest(self, release=None):
        release = release or self.release
        return json.dumps({field: getattr(release, field) for field in (
            "version", "size", "commit", "sha256", "signature")}).encode()

    def test_manifest_recognizes_only_newer_numeric_versions(self):
        with patch.object(client, "_open", side_effect=lambda *args: _Response(self._manifest())) as fetch:
            self.assertEqual(client.check_update("0.1.9"), self.release)
            self.assertIsNone(client.check_update("0.1.10"))
            self.assertIsNone(client.check_update("0.2.0"))
        self.assertEqual(fetch.call_args.args[:2], ("desktop-updates", "manifest.json"))

    def test_contents_api_and_cdn_use_same_repository_and_verified_bytes(self):
        with patch.object(client, "build_opener") as opener:
            fetch = opener.return_value.open
            fetch.side_effect = [_Response(self._manifest()), TimeoutError(), _Response(self.payload)]
            release = client.check_update("0.1.9")
            self.assertEqual(client.download_update(release, self.folder).read_bytes(), self.payload)
            requests = [call.args[0] for call in fetch.call_args_list]
            self.assertEqual([r.full_url for r in requests], [
                "https://api.github.com/repos/sudipchakraborty/FlowPilot/contents/manifest.json?ref=desktop-updates",
                f"https://api.github.com/repos/sudipchakraborty/FlowPilot/contents/FlowPilot.exe?ref={release.commit}",
                f"https://raw.githubusercontent.com/sudipchakraborty/FlowPilot/{release.commit}/FlowPilot.exe",
            ])
            self.assertTrue(all(not r.has_header("Authorization") for r in requests))
            self.assertEqual(requests[0].get_header("Accept"), "application/vnd.github.raw+json")

    def test_invalid_manifest_or_bad_signature_is_rejected(self):
        valid = self._manifest()
        for value in [b"x" * 65536, b"{}", b"[]", b"{", b'{"version":"0.1.9",' + valid[1:],
                      b'{"url":"untrusted",' + valid[1:], valid.replace(b"0.1.10", b"0.2.10"),
                      self._manifest(self._signed_release(self.payload, version="1.2.3-beta")),
                      self._manifest(self._signed_release(self.payload, commit="../untrusted")),
                      self._manifest(self._signed_release(self.payload, size=True)),
                      self._manifest(self._signed_release(self.payload, size=200 * 1024 * 1024)),
                      self._manifest(replace(self.release, signature="invalid"))]:
            with self.subTest(length=len(value)), patch.object(client, "_open", return_value=_Response(value)):
                with self.assertRaises(client.UpdateError):
                    client.check_update("0.1.0")

    def test_download_uses_the_signed_commit_and_never_overwrites_other_files(self):
        (self.folder / "FlowPilot.exe").write_bytes(b"old")
        with patch.object(client, "_open", return_value=_Response(self.payload)) as fetch:
            staged = client.download_update(self.release, self.folder)
        self.assertEqual(fetch.call_args.args[:2], (self.release.commit, "FlowPilot.exe"))
        self.assertEqual(staged.read_bytes(), self.payload)
        self.assertEqual((self.folder / "FlowPilot.exe").read_bytes(), b"old")

    def test_download_failure_does_not_leave_an_installable_file(self):
        for value in [self.payload[:-1], self.payload + b"x", b"X" * len(self.payload), TimeoutError()]:
            with patch.object(client, "_open", side_effect=[value if isinstance(value, Exception) else _Response(value)]):
                with self.assertRaises(client.UpdateError):
                    client.download_update(self.release, self.folder)
            self.assertFalse(list(self.folder.iterdir()))
        with patch.object(client, "_open") as fetch:
            with self.assertRaises(client.UpdateError):
                client.download_update(replace(self.release, commit="01" * 20), self.folder)
            fetch.assert_not_called()

    def test_cannot_update_python_or_an_unrelated_program(self):
        download = self.folder / "incoming.exe"
        download.write_bytes(self.payload)
        other = self.folder / "other.exe"
        other.write_bytes(b"prior")
        with patch.object(subprocess, "Popen") as start:
            with self.assertRaises(client.UpdateError):
                install.launch_install(self.release, download, Path(sys.executable), [])
            with patch.object(sys, "frozen", True, create=True), self.assertRaises(client.UpdateError):
                install.launch_install(self.release, download, other, [])
            start.assert_not_called()

    def test_restart_preserves_custom_library_and_rejects_extra_commands(self):
        path = self.folder / "Test '$x;[] & Space" / "existing library.json"
        self.assertEqual(install._restart_arguments(["--library", str(path)]),
                         f'--library "{path.resolve()}"')
        self.assertEqual(install._restart_arguments(["--workspace", str(path)]),
                         f'--workspace "{path.resolve()}"')
        with self.assertRaises(client.UpdateError):
            install._restart_arguments(["--library", str(path), "--import-from", "unsafe"])

    @unittest.skipUnless(os.name == "nt", "Windows helper")
    def test_windows_helper_waits_for_both_processes_and_rolls_back(self):
        # Use copies of local Windows utilities in place of a live FlowPilot EXE.
        # findstr with a search expression waits for stdin EOF. Without one it
        # exits immediately, including after rollback. whoami succeeds and where without
        # arguments returns nonzero. No external network or installed app needed.
        system = Path(os.environ["SystemRoot"]) / "System32"
        folder = self.folder / "Test '$x;[] & Space"
        folder.mkdir()
        for scenario in ("good", "failed", "tampered"):
            with self.subTest(scenario=scenario), ExitStack() as resources:
                target = folder / f"{scenario}.exe"
                incoming = folder / f"{scenario}-incoming.exe"
                shutil.copyfile(system / "findstr.exe", target)
                shutil.copyfile(system / ("where.exe" if scenario == "failed" else "whoami.exe"), incoming)
                previous = target.read_bytes()
                release = self._signed_release(incoming.read_bytes())
                if scenario == "tampered":
                    incoming.write_bytes(bytes(release.size))
                running = [resources.enter_context(subprocess.Popen(
                    [str(target), "needle"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    cwd=folder, creationflags=subprocess.CREATE_NO_WINDOW,
                )) for _ in range(2)]
                resources.enter_context(patch.object(sys, "frozen", True, create=True))
                resources.enter_context(patch.object(sys, "executable", str(target)))
                resources.enter_context(patch.object(install, "_process_ids", return_value=[p.pid for p in running]))
                if scenario == "tampered":
                    with self.assertRaises(client.UpdateError):
                        install.launch_install(release, incoming, target, [])
                    self.assertEqual(target.read_bytes(), previous)
                    continue

                launch = subprocess.Popen
                helpers = []

                def capture(*args, **kwargs):
                    helper = launch(*args, **kwargs)
                    helpers.append(helper)
                    return helper

                with patch.object(subprocess, "Popen", side_effect=capture):
                    install.launch_install(release, incoming, target, [])
                helper, = helpers
                self.assertEqual(target.read_bytes(), previous)
                running[0].stdin.close()
                running[0].wait(timeout=5)
                time.sleep(0.15)
                self.assertIsNone(helper.poll())
                running[1].stdin.close()
                running[1].wait(timeout=5)
                self.assertEqual(helper.wait(timeout=45), int(scenario == "failed"))
                if scenario == "good":
                    self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), release.sha256)
                else:
                    self.assertEqual(target.read_bytes(), previous)
                self.assertFalse(incoming.exists())
