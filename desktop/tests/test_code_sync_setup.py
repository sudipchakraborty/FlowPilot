"""Check the Windows sign-in registration in isolation from the real Startup folder."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


_SCRIPT = Path(__file__).resolve().parents[2] / "Set-CodeSync.ps1"
_ORIGIN = "https://github.com/sudipchakraborty/FlowPilot.git"

# Use the real shortcut writer only in the fixture directory, and never launch a watcher.
_HARNESS = r"""
$ErrorActionPreference = 'Stop'
$realShell = New-Object -ComObject WScript.Shell
function New-Object {
    param($ComObject)
    if ($ComObject -ne 'WScript.Shell') { throw 'Unexpected COM object' }
    $proxy = [pscustomobject]@{SpecialFolders = @{Startup = $env:TEST_STARTUP; Desktop = $env:TEST_DESKTOP}}
    $proxy | Add-Member ScriptMethod CreateShortcut {
        param($path)
        if ((Split-Path $path -Parent) -notin @($env:TEST_STARTUP, $env:TEST_DESKTOP)) {
            throw 'Unexpected shortcut location'
        }
        return $realShell.CreateShortcut($path)
    }
    return $proxy
}
function Start-Process {
    param($FilePath, $ArgumentList, $WorkingDirectory, $WindowStyle)
    if ($env:TEST_FAIL_START) { throw 'Process launch failed' }
    $link = $realShell.CreateShortcut((Join-Path $env:TEST_STARTUP 'FlowPilot Code Sync.lnk'))
    if ($link.TargetPath -ne $FilePath -or $link.Arguments -cne ($ArgumentList -join ' ') -or
            $link.WorkingDirectory -ne $WorkingDirectory) { throw 'Watcher and shortcut differ' }
    @($FilePath, ($ArgumentList -join ' '), $WorkingDirectory, $WindowStyle) |
        ConvertTo-Json | Set-Content -LiteralPath 'started.json' -Encoding utf8
}
& .\Set-CodeSync.ps1
"""


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell") and shutil.which("git"), "Windows setup")
class CodeSyncSetupTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.startup = base / "Startup"
        self.startup.mkdir()
        self.shortcut = self.startup / "FlowPilot Code Sync.lnk"
        self.root = base / "Source checkout"
        self.desktop = self.root / "desktop"
        self.python = self.desktop / ".venv" / "Scripts" / "pythonw.exe"
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        (self.desktop / "flowpilot_desktop").mkdir()
        (self.desktop / "flowpilot_desktop" / "source_sync.py").touch()
        self.marker = self.root / ".git" / "flowpilot-source.enabled"
        self.screen = base / "Desktop"
        self.screen.mkdir()
        self.env = dict(os.environ, TEST_STARTUP=str(self.startup), TEST_DESKTOP=str(self.screen),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", _ORIGIN)
        self.git("config", "branch.main.remote", "origin")
        self.git("config", "branch.main.merge", "refs/heads/main")
        # Resolve @{upstream} in a disposable repository without contacting a remote.
        oid = subprocess.check_output(["git", "hash-object", "-w", "--stdin"], cwd=self.root,
                                      env=self.env, input=b"").decode().strip()
        self.git("update-ref", "refs/remotes/origin/main", oid)
        self.git("config", "user.name", "Example")
        self.git("config", "user.email", "owner@example.test")
        shutil.copyfile(_SCRIPT, self.root / _SCRIPT.name)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True)

    def setup_sync(self, option="", *, success=True):
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
             "-Command", _HARNESS.rstrip() + " " + option],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(completed.returncode == 0, success, completed.stdout + completed.stderr)
        return completed.stdout + completed.stderr

    def test_registration_status_and_removal_are_scoped_to_the_checkout(self):
        import msvcrt

        self.setup_sync()
        self.assertEqual(self.marker.read_text(encoding="utf-8-sig").strip(), str(self.root))
        self.assertTrue(self.shortcut.is_file())
        self.assertEqual(json.loads((self.root / "started.json").read_text(encoding="utf-8-sig")),
                         [str(self.python), "-m flowpilot_desktop.source_sync watch", str(self.desktop), "Hidden"])
        status = self.marker.with_name("flowpilot-source-status.json")
        status.write_text('{"message":"Up to date"}', encoding="utf-8")
        with self.marker.with_name("flowpilot-watch.lock").open("w+b") as lock:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            output = self.setup_sync("-Status")
            self.assertIn("running", output.lower())
            self.assertIn("Up to date", output)
        self.assertIn("stopped", self.setup_sync("-Status").lower())
        self.setup_sync("-Disable")
        self.assertFalse(self.shortcut.exists())
        self.assertFalse(self.marker.exists())
        self.assertTrue(status.exists())

    def test_another_checkouts_shortcut_is_never_replaced_or_removed(self):
        self.setup_sync()
        original = self.shortcut.read_bytes()
        self.root = self.root.parent / "Second checkout"
        self.root.mkdir()
        (self.root / ".git").mkdir()
        shutil.copyfile(_SCRIPT, self.root / _SCRIPT.name)
        self.assertIn("another checkout", self.setup_sync(success=False).lower())
        self.setup_sync("-Disable")
        self.assertEqual(self.shortcut.read_bytes(), original)
        self.assertTrue(self.marker.exists())

    def test_existing_library_can_have_a_separate_source_shortcut_without_replacing_installer_link(self):
        old = self.screen / "FlowPilot.lnk"
        old.write_bytes(b"existing shortcut")
        library = self.root / "home workspace.json"
        self.setup_sync('-Library ".\\home workspace.json"', success=False)
        self.assertFalse(self.marker.exists())
        library.write_text("{}")
        self.setup_sync('-Library ".\\home workspace.json"')
        shortcut = self.screen / "FlowPilot (source).lnk"
        self.assertTrue(shortcut.exists())
        self.assertEqual(old.read_bytes(), b"existing shortcut")
        self.assertEqual(library.read_text(), "{}")
        self.assertIn(str(library).encode("utf-16-le"), shortcut.read_bytes())
        (self.root / "other.json").write_text("{}")
        self.setup_sync('-Library .\\other.json', success=False)
        self.assertIn(str(library).encode("utf-16-le"), shortcut.read_bytes())

    def test_rejects_a_different_push_destination_or_missing_git_identity(self):
        self.git("remote", "set-url", "--push", "origin", "https://example.test/other.git")
        self.setup_sync(success=False)
        self.git("remote", "set-url", "--push", "origin", _ORIGIN)
        self.git("config", "--unset", "user.email")
        self.setup_sync(success=False)
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.shortcut.exists())

    def test_no_partial_registration_when_upstream_missing_or_watcher_cannot_start(self):
        self.env["TEST_FAIL_START"] = "1"
        self.setup_sync(success=False)
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.shortcut.exists())
        del self.env["TEST_FAIL_START"]
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.setup_sync(success=False)
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.shortcut.exists())
