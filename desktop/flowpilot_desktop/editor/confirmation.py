"""! Double confirmation for destructive workspace commands."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QMessageBox

from ..selectors import descendants


def confirmed_delete(parent, snapshot, item_id):
    """! Return a delete action only after a warning and an exact item key entry."""
    item = next((entry for entry in snapshot["items"] if entry["id"] == item_id), None)
    if item is None:
        return None
    kind = "project" if item["kind"] == "project" else "item"
    count = len(descendants(snapshot["items"], item_id))
    summary = f"Delete {item['key']} · {item['title']} and its comments?"
    if count:
        summary += f" This also deletes {count} {'child item' if count == 1 else 'descendant items'}."
    confirmation = QMessageBox(parent)
    confirmation.setWindowTitle(f"Delete {kind}?")
    confirmation.setIcon(QMessageBox.Icon.Warning)
    confirmation.setTextFormat(Qt.TextFormat.PlainText)
    confirmation.setText(summary)
    confirmation.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
    confirmation.button(QMessageBox.StandardButton.Yes).setText("Continue")
    confirmation.setDefaultButton(QMessageBox.StandardButton.Cancel)
    confirmation.setEscapeButton(QMessageBox.StandardButton.Cancel)
    if confirmation.exec() != QMessageBox.StandardButton.Yes:
        return None
    typed, accepted = QInputDialog.getText(parent, f"Confirm {kind} deletion", f"Type {item['key']} to delete.")
    if not accepted:
        return None
    if typed.strip() != item["key"]:
        QMessageBox.warning(parent, "Deletion canceled", "The entered key did not match.")
        return None
    return {"type": "deleteItem", "id": item_id, "confirmation": item["key"]}
