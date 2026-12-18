import os
import unittest

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from flowpilot_desktop.core import apply_action
from flowpilot_desktop.editor import ItemDialog
from tests.test_core import seed_data


class ItemDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.app = QApplication.instance() or QApplication([])

    def test_add_child_from_details_keeps_the_selected_parent_and_its_draft(self):
        snapshot = seed_data()

        def dispatch(action):
            nonlocal snapshot
            snapshot = apply_action(snapshot, action)
            return snapshot

        popup = ItemDialog(snapshot, dispatch, item_id='nested')
        self.addCleanup(popup.deleteLater)
        popup.show()
        popup.fields.title.setText('Unsaved parent title')
        popup.comment.setPlainText('Unsaved parent comment')
        action = next((button for button in popup.findChildren(QPushButton) if button.text() == 'Add child Item'), None)
        self.assertIsNotNone(action)
        self.assertTrue(action.isVisible())
        parent_selectors = []

        def fill_child():
            dialog = self.app.activeModalWidget()
            try:
                parent_selectors.append(dialog.fields.parent_selector)
                dialog.fields.title.setText('New nested follow-up')
                dialog.save_button.click()
            finally:
                if dialog.isVisible():
                    dialog.done(QDialog.DialogCode.Rejected)

        QTimer.singleShot(0, fill_child)
        action.click()

        self.assertEqual(parent_selectors, [None])
        children = [item for item in snapshot['items'] if item['parentId'] == 'nested']
        self.assertEqual([(item['title'], item['kind']) for item in children], [('New nested follow-up', 'subtask')])
        self.assertIn('New nested follow-up', popup.children.item(0).text())
        self.assertEqual(popup.fields.title.text(), 'Unsaved parent title')
        self.assertEqual(popup.comment.toPlainText(), 'Unsaved parent comment')
