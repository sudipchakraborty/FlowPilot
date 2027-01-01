"""Exercise the Windows source launcher with real links on a disposable desktop."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from flowpilot_desktop.desktop_shortcut import label_shortcut


_LAUNCHER = Path(__file__).resolve().parents[2] / "Run-Desktop.ps1"

# Redirect only the desktop lookup. Windows still saves and reloads the actual .lnk.
_SHELL = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$shortcut = Join-Path $env:TEST_DESKTOP 'FlowPilot.lnk'
function New-Object {
    param($ComObject)
    if ($ComObject -ne 'WScript.Shell') { throw 'Unexpected COM object' }
    $proxy = [pscustomobject]@{SpecialFolders = @{Desktop = $env:TEST_DESKTOP}}
    $proxy | Add-Member ScriptMethod CreateShortcut {
        param($path)
        if ((Split-Path $path -Parent) -ne $env:TEST_DESKTOP) { throw 'Unexpected shortcut location' }
        return $shell.CreateShortcut($path)
    }
    return $proxy
}
function New-InstallerLink {
    param($target = $env:TEST_EXE, $arguments = ('--library "{0}"' -f $env:TEST_HOME))
    $link = $shell.CreateShortcut($shortcut)
    $link.TargetPath = $target
    $link.Arguments = $arguments
    $link.WorkingDirectory = Split-Path $target
    $link.IconLocation = "$target,0"
    $link.Save()
}
"""


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell"), "Windows shortcuts")
class DesktopShortcutTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = base / "Source checkout"
        self.desktop = self.root / "desktop"
        self.desktop.mkdir(parents=True)
        self.launcher = self.root / _LAUNCHER.name
        shutil.copyfile(_LAUNCHER, self.launcher)
        local = base / "Local"
        self.exe = local / "Programs/FlowPilot/FlowPilot.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        self.link = base / "Redirected desktop/FlowPilot.lnk"
        self.link.parent.mkdir()
        self.library = self.root / "data/desktop-workspace.json"
        self.library.parent.mkdir()
        self.library.write_text("{}")
        self.env = dict(os.environ, LOCALAPPDATA=str(local), TEST_DESKTOP=str(self.link.parent),
                        TEST_EXE=str(self.exe), TEST_HOME=str(self.library))
        venv = self.desktop / ".venv"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", venv], check=True)
        (self.desktop / "requirements.txt").write_bytes(b"")
        (venv / "flowpilot-requirements.sha256").write_text(hashlib.sha256(b"").hexdigest())
        self.app = self.desktop / "flowpilot_desktop.py"
        self.app.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n")

    def powershell(self, script):
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
             "-Command", _SHELL + script], cwd=self.root, env=self.env,
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def test_desktop_executes_updated_source_with_original_library_and_icon(self):
        self.powershell(r"""
            New-InstallerLink
            & .\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly
        """)
        # Change the application after setup. Launch the saved shortcut as Explorer does.
        self.app.write_text(
            "import json, pathlib, sys\n"
            "pathlib.Path('updated.json').write_text(json.dumps(sys.argv[1:]))\n"
        )
        icon = self.powershell("""
            $saved = $shell.CreateShortcut($shortcut)
            if ($saved.TargetPath -eq $env:TEST_EXE) { throw 'Still runs the packaged app' }
            $saved.IconLocation
            $process = Start-Process -FilePath $shortcut -WindowStyle Hidden -Wait -PassThru
            if ($process.ExitCode -ne 0) { throw "Launcher failed ($($process.ExitCode))" }
        """)
        self.assertEqual(icon, f"{self.exe},0")
        result = self.desktop / "updated.json"
        self.assertTrue(result.exists(), "The desktop did not open the updated checkout")
        self.assertEqual(json.loads(result.read_text()), ["--library", str(self.library)])
        self.assertEqual(self.library.read_text(), "{}")

    def test_only_an_opted_in_checkout_repairs_a_reset_installer_link(self):
        args = self.powershell(r"""
            New-InstallerLink
            $before = (Get-FileHash -LiteralPath $shortcut).Hash
            & .\Run-Desktop.ps1 -Console
            if ((Get-FileHash -LiteralPath $shortcut).Hash -ne $before) { throw 'Changed before opt-in' }
            & .\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly
            New-InstallerLink
            & .\Run-Desktop.ps1 -Console
            $shell.CreateShortcut($shortcut).Arguments
        """)
        self.assertIn(str(self.launcher), args)
        self.assertIn(str(self.library), args)
        previous = self.link.stat().st_mtime_ns
        self.powershell(r"& .\Run-Desktop.ps1 -Console")
        self.assertEqual(self.link.stat().st_mtime_ns, previous)

    def test_standard_installer_link_can_switch_to_source_with_its_default_library(self):
        home = Path(self.env["LOCALAPPDATA"]) / "FlowPilot/data/desktop-workspace.json"
        home.parent.mkdir(parents=True)
        home.write_text('{"home":1}')
        self.env["TEST_HOME"] = str(home)
        args = self.powershell(r"""
            New-InstallerLink -arguments ''
            & .\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly -Library $env:TEST_HOME
            $shell.CreateShortcut($shortcut).Arguments
        """)
        self.assertIn(str(self.launcher), args)
        self.assertIn(str(home), args)
        self.assertEqual(home.read_text(), '{"home":1}')

    def test_reset_icon_is_repaired_and_renamed_for_each_version(self):
        package = self.root / "package.json"
        package.write_text('{"version": "0.2.1"}')
        # The installer link has no library argument, and its default library was never created.
        self.powershell(r"""
            New-InstallerLink -arguments ''
            & .\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly
        """)
        self.assertEqual([p.name for p in self.link.parent.iterdir()], ["FlowPilot 0.2.1.lnk"])
        package.write_text('{"version": "0.3.0"}')
        args = self.powershell(r"""
            & .\Run-Desktop.ps1 -Console
            $shell.CreateShortcut((Join-Path $env:TEST_DESKTOP 'FlowPilot 0.3.0.lnk')).Arguments
        """)
        self.assertEqual([p.name for p in self.link.parent.iterdir()], ["FlowPilot 0.3.0.lnk"])
        self.assertIn(str(self.library), args)

    def test_empty_default_link_is_kept_when_its_library_exists(self):
        home = Path(self.env["LOCALAPPDATA"]) / "FlowPilot/data/desktop-workspace.json"
        home.parent.mkdir(parents=True)
        home.write_text("{}")
        self.powershell(r"""
            New-InstallerLink -arguments ''
            $refused = $false
            try { & .\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly } catch { $refused = $true }
            if (-not $refused) { throw 'Replaced a shortcut to another library' }
        """)

    def test_running_app_labels_only_its_own_icon(self):
        self.powershell("New-InstallerLink")
        folder = self.link.parent
        notes = folder / "FlowPilot notes.lnk"
        shutil.copyfile(self.link, notes)
        self.assertIsNone(label_shortcut(folder, "0.2.2", executable=self.root / "Other.exe"))
        self.assertIsNone(label_shortcut(folder, "0.2.2", launcher=self.launcher))
        before = self.link.read_bytes()
        for version in ("0.2.2", "0.10.0"):
            renamed = label_shortcut(folder, version, executable=self.exe)
            self.assertEqual(renamed.name, f"FlowPilot {version}.lnk")
            self.assertEqual(renamed.read_bytes(), before)
        self.assertIsNone(label_shortcut(folder, "0.10.0", executable=self.exe))
        self.assertEqual(len(list(folder.iterdir())), 2)
        renamed.unlink()
        self.powershell(r"& .\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly")
        self.assertEqual(label_shortcut(folder, "0.3.0", launcher=self.launcher).name, "FlowPilot 0.3.0.lnk")

    def test_other_library_or_unrelated_app_is_never_replaced(self):
        for exe, args in [(self.exe, '--library "other.json"'), (Path(sys.executable), "")]:
            with self.subTest(exe=exe):
                self.env["TEST_EXE"] = str(exe)
                self.env["TEST_ARGS"] = args
                self.powershell(r"""
                    New-InstallerLink $env:TEST_EXE ([string]$env:TEST_ARGS)
                    $before = (Get-FileHash -LiteralPath $shortcut).Hash
                    $refused = $false
                    try { & .\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly }
                    catch { $refused = $_.Exception.Message.Contains('FlowPilot.lnk') }
                    if (-not $refused -or (Get-FileHash -LiteralPath $shortcut).Hash -ne $before) {
                        throw 'Expected a shortcut conflict and an unchanged link'
                    }
                """)
