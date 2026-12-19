"""Local opt-in, file monitoring and handoff between the app and watcher."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from flowpilot_desktop import source_sync as sync
from flowpilot_desktop.source_git import SourceSyncError


class SourceSyncTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.git = self.root / '.git'
        self.git.mkdir()
        self.marker = self.git / 'flowpilot-source.enabled'
        self.marker.write_text(str(self.root), encoding='utf-8-sig')

    def test_only_an_enabled_source_checkout_can_start_git(self):
        self.assertTrue(sync.enabled(self.root))
        with patch.object(sys, 'frozen', True, create=True):
            self.assertFalse(sync.enabled(self.root))
        self.marker.write_text(str(self.root.parent))
        self.assertFalse(sync.enabled(self.root))
        self.marker.unlink()
        with patch.object(sync, 'SourceGit') as git:
            sync.synchronize(self.root)
            git.assert_not_called()

    def test_saves_are_batched_and_local_data_does_not_schedule_a_push(self):
        watcher = sync.ChangeMonitor(self.root)
        self.assertFalse(watcher.due(0))
        self.assertTrue(watcher.due(3))
        watcher.finished(4, success=True)
        (self.root / 'data').mkdir()
        (self.root / 'data/workspace.json').write_text('{}')
        self.assertFalse(watcher.due(10))
        code = self.root / 'src/app.js'
        code.parent.mkdir()
        code.write_text('initial')
        self.assertFalse(watcher.due(11))
        code.write_text('revised contents')
        self.assertFalse(watcher.due(13))
        self.assertFalse(watcher.due(14))
        self.assertTrue(watcher.due(16))
        watcher.finished(17, success=False)
        self.assertFalse(watcher.due(20))
        self.assertTrue(watcher.due(78))

    def test_final_pass_catches_an_edit_during_push_and_records_status(self):
        engine = Mock()
        engine.head.side_effect = ['a', 'b']
        engine.sync.return_value = 'Pushed source changes'
        engine.changes.side_effect = [('src/file.js',), ()]
        with patch.object(sync, 'SourceGit', return_value=engine):
            result = sync.synchronize(self.root)
        self.assertTrue(result)
        self.assertEqual(engine.sync.call_count, 2)
        self.assertFalse(any(call.kwargs['pull'] for call in engine.sync.call_args_list))
        status = json.loads((self.git / 'flowpilot-source-status.json').read_text())
        self.assertTrue(status['ok'])
        self.assertEqual(status['commit'], 'b')

    def test_failed_compare_records_pending_status_without_staging(self):
        engine = Mock()
        engine.sync.side_effect = SourceSyncError('Branches diverged')
        with patch.object(sync, 'SourceGit', return_value=engine), self.assertRaises(SourceSyncError):
            sync.synchronize(self.root, pull=True)
        self.assertTrue(engine.sync.call_args.kwargs['pull'])
        status = json.loads((self.git / 'flowpilot-source-status.json').read_text())
        self.assertFalse(status['ok'])
        self.assertIn('diverged', status['message'])
