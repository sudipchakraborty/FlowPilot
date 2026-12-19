"""Opt-in source-code handoff for a developer checkout, independent of project sync."""

import os
import sys
from datetime import datetime
from pathlib import Path
from time import monotonic

from .core import WorkspaceError
from .core.json_file import write_json_atomically
from .core.repository import _acquire_lock
from .source_git import SourceGit, SourceSyncError
from .source_policy import SOURCE_DIRS, TRACKED_FILES, allowed_path


def enabled(root):
    """Opt-in is machine-local, tied to this path and never included in a Git checkout."""
    if getattr(sys, 'frozen', False):
        return False
    try:
        path = (root / '.git/flowpilot-source.enabled').read_text(encoding='utf-8-sig').strip()
        return Path(path) == root.resolve()
    except (OSError, ValueError):
        return False


def synchronize(root, *, pull=False, notify=lambda text: None):
    """Serialize startup, save and exit checks. Return whether the checked-out revision changed."""
    if not enabled(root):
        return False
    directory = root / '.git'
    status = directory / 'flowpilot-source-status.json'

    def record(ok, message, commit=None):
        write_json_atomically(status, {
            'time': datetime.now().astimezone().isoformat(timespec='seconds'),
            'ok': ok, 'message': message, 'commit': commit,
        })

    with (directory / 'flowpilot-source.lock').open('a+b') as stream:
        deadline = monotonic() + 60
        while True:
            try:
                _acquire_lock(stream)
                break
            except WorkspaceError as error:
                if error.code != 'workspace_busy' or monotonic() >= deadline:
                    raise SourceSyncError('Another code sync is still running. Try again shortly.') from None
                notify('Waiting for the current code transfer…')
        if not enabled(root):
            return False
        try:
            git = SourceGit(root, active=lambda: enabled(root))
            before = git.head()
            for attempt in range(3):
                message = git.sync(pull=pull and attempt == 0, notify=notify)
                if not git.changes():
                    after = git.head()
                    record(True, message, after)
                    return before != after
                notify('Checking edits saved during the push…')
            raise SourceSyncError('More code was saved during sync. Let the edits finish and retry.')
        except SourceSyncError as error:
            record(False, str(error))
            raise


def _fingerprint(root):
    """Poll file metadata only. Never walk workspace data, virtual environments or Git objects."""
    snapshot = {}

    def inspect(name):
        try:
            stat = (root / name).lstat()
        except OSError:
            return
        snapshot[name] = (stat.st_mtime_ns, stat.st_size, stat.st_ino)

    for name in (*TRACKED_FILES, '.git/HEAD', '.git/refs/heads/main'):
        inspect(name)
    for folder in SOURCE_DIRS:
        for base, dirs, files in os.walk(root / folder):
            dirs[:] = [d for d in dirs if not d.startswith('.') and d not in
                       ('node_modules', '__pycache__', 'dist', 'build', 'venv', 'vendor', 'coverage')]
            for filename in files:
                name = (Path(base) / filename).relative_to(root).as_posix()
                if allowed_path(name, new=True):
                    inspect(name)
    return snapshot


class ChangeMonitor:
    """Group a burst of saves, including editor replacements, into one Git commit."""

    def __init__(self, root):
        self.root = root
        self.previous = None
        self.next_check = 0

    def due(self, now):
        current = _fingerprint(self.root)
        if current != self.previous:
            self.previous = current
            self.next_check = now + 3
        return now >= self.next_check

    def finished(self, now, *, success):
        self.next_check = now + (300 if success else 60)


def watch(root):
    """Run a single visible notification-area watcher for this checkout at Windows sign-in."""
    if not enabled(root):
        return 1
    with (root / '.git/flowpilot-watch.lock').open('a+b') as stream:
        try:
            _acquire_lock(stream)
        except WorkspaceError:
            return 0  # Another copy already watches this checkout.
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

        from .background import BackgroundJob
        from .theme import apply_theme

        app = QApplication(['FlowPilot Code Sync'])
        app.setQuitOnLastWindowClosed(False)
        apply_theme(app)
        monitor = ChangeMonitor(root)
        worker = BackgroundJob()
        tray = QSystemTrayIcon(QIcon(str(root / 'public/flowpilot.svg')))
        menu = QMenu()
        status = menu.addAction('Watching FlowPilot source files')
        status.setEnabled(False)
        check = menu.addAction('Check and push code now')
        last_warning = ''

        def show(message):
            status.setText(message.replace('&', '&&'))
            tray.setToolTip(f'FlowPilot code sync\n{message}')

        def completed(changed, error):
            nonlocal last_warning
            monitor.finished(monotonic(), success=error is None)
            check.setEnabled(True)
            if error is None:
                show('Code synced at ' + datetime.now().strftime('%H:%M:%S'))
                last_warning = ''
                return
            warning = str(error) if isinstance(error, SourceSyncError) else 'Check Git and the checkout permissions.'
            show(warning)
            if warning != last_warning:
                tray.showMessage('FlowPilot code sync needs attention', warning, QSystemTrayIcon.MessageIcon.Warning)
                last_warning = warning

        def tick(manual=False):
            if worker.running:
                return
            if not enabled(root):
                app.quit()
            elif manual or monitor.due(monotonic()):
                show('Checking FlowPilot code on GitHub…')
                check.setEnabled(False)
                worker.start(synchronize, root)

        worker.finished.connect(completed, Qt.ConnectionType.QueuedConnection)
        check.triggered.connect(lambda: tick(True))
        tray.setContextMenu(menu)
        show(status.text())
        tray.show()
        timer = QTimer()
        timer.timeout.connect(tick)
        timer.start(1000)
        tick()
        try:
            return app.exec()
        finally:
            timer.stop()
            timer.timeout.disconnect(tick)
            worker.finished.disconnect(completed)
            check.triggered.disconnect()
            tray.hide()
            tray.setContextMenu(None)
            # Release the menu and tray on the GUI thread before Python tears down Qt.
            app.shutdown()


if __name__ == '__main__':
    if sys.argv[1:] != ['watch']:
        raise SystemExit('Usage: python -m flowpilot_desktop.source_sync watch')
    raise SystemExit(watch(Path(__file__).resolve().parents[2]))
