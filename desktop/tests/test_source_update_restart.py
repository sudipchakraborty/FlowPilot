"""Exercise a real Git update and Python/Qt restart using only disposable files."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest


# Record each interpreter and its loaded revision. Pin the fixture to a local origin.
_START = """
import json, os, sys
from pathlib import Path
from .revision import revision
from . import source_updates

base = Path(__file__).resolve().parents[3]
trace = base / 'events'
def record(*args):
    with trace.open('a', encoding='utf-8') as stream:
        print(json.dumps([os.getpid(), *args]), file=stream)

record(revision, str(Path.cwd()), sys.argv[1:])
if len(trace.read_text(encoding='utf-8').splitlines()) > 2:
    raise SystemExit('Unexpected third launch')
source_updates.REMOTE_URL = (base / 'publisher').as_uri()
"""

# Stop at the library boundary, before sign-in, workspace sync or persistent settings.
_DESKTOP = """
from . import record
class DesktopWorkspaces:
    def __init__(self, library, *args, **kwargs):
        record('opened', str(library.home))
    def run(self, *args, **kwargs):
        return 0
"""


@unittest.skipUnless(shutil.which("git"), "Requires local Git")
class SourceUpdateRestartTests(unittest.TestCase):
    def test_only_updated_interpreter_opens_the_original_library(self):
        base = Path(self.enterContext(TemporaryDirectory(prefix="FlowPilot startup "))).resolve()
        publisher, client = base / "publisher", base / "client"
        entry = publisher / "desktop" / "flowpilot_desktop" / "revision.py"
        entry.parent.mkdir(parents=True)
        entry.write_text("revision = 'old'\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("FLOWPILOT_", "GIT_", "PYTHONPATH"))}
        env.update(QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1", GIT_ALLOW_PROTOCOL="file",
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

        def git(root, *args):
            command = ["git", "-c", "user.name=Local", "-c", "user.email=test@example.invalid", *args]
            return subprocess.run(command, cwd=root, env=env, capture_output=True, check=True, timeout=15).stdout

        git(publisher, "init", "-b", "main", "--template=")
        git(publisher, "add", "desktop")
        git(publisher, "commit", "-m", "Original app")
        git(base, "clone", "-c", "protocol.allow=never", "-c", "protocol.file.allow=always",
            publisher.as_uri(), str(client))
        entry.write_text("revision = 'updated'\n", encoding="utf-8")
        git(publisher, "commit", "-am", "Updated app")
        latest = git(publisher, "rev-parse", "HEAD")

        # Keep all unchanged application modules outside this one-file Git history.
        app = client / "desktop" / "flowpilot_desktop"
        shutil.copytree(Path(__file__).resolve().parents[1] / app.name, app, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        (app / "__init__.py").write_text(_START, encoding="utf-8")
        (app / "desktop_workspaces.py").write_text(_DESKTOP, encoding="utf-8")
        exclude = client / ".git/info/exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("/desktop/flowpilot_desktop/\n/package.json\n", encoding="utf-8")
        (client / "package.json").write_text('{"version": "0.0.1"}', encoding="utf-8")  # Startup shows the version.
        library = base / "existing library.json"
        library.write_bytes(b"{}")
        arguments = ["--library", str(library)]
        command = [sys.executable, "-m", "flowpilot_desktop", *arguments]
        result = subprocess.run(command, cwd=client / "desktop", env=env, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        trace = base / "events"
        deadline = time.monotonic() + 15
        while '"opened"' not in trace.read_text(encoding="utf-8") and time.monotonic() < deadline:
            time.sleep(0.05)
        events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([event[1] for event in events], ["old", "updated", "opened"])
        status = json.loads((client / ".git/flowpilot-update-status.json").read_text(encoding="utf-8"))
        self.assertTrue(status["ok"], status)
        self.assertIn("updated", status["message"].lower())  # A second check would report "up to date".
        self.assertNotEqual(events[0][0], events[1][0])
        self.assertEqual(events[1][2:], [str(client / "desktop"), arguments])
        self.assertEqual(events[2], [events[1][0], "opened", str(library)])
        self.assertEqual(library.read_bytes(), b"{}")
        self.assertEqual(git(client, "rev-parse", "HEAD"), latest)
        self.assertEqual(git(publisher, "rev-parse", "HEAD"), latest)
