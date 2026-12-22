"""! Personal settings editor shared by local and LAN sign-in sessions."""

import re
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLayout,
    QLineEdit, QVBoxLayout,
)

from .background import BackgroundJob
from .camera_capture import capture_photo
from .collaboration.profile import MAX_AVATAR_SIDE, MAX_DISPLAY_NAME
from .controls import button, text_label
from .password_field import PasswordField
from .profile_controls import avatar_pixmap, profile_image_png, profile_png


class ProfileDialog(QDialog):
    """! Edit just the active account, staging all changes until Save.

    @param account Authenticated profile, or None for a password-only prompt with a verifying callback.
    @param save_profile Callback taking changed fields and returning the updated account.
    @param workspace_name Display name of the workspace whose password can be changed.
    @param on_password_changed Optional callback for a previously remembered sign-in.
    @param parent Owning window for this session.
    """

    @classmethod
    def for_login(cls, accounts, username, workspace_name, *, on_password_changed=None, parent=None):
        """! Prompt for a private password change without loading a profile before authentication.

        @param accounts Credential store for the chosen destination.
        @param username Exact sign-in name at that destination.
        @param workspace_name Display label for the selected workspace.
        """
        def change(*, current_password, new_password):
            actor = accounts.authenticate(username, current_password)
            return accounts.save_profile(actor, current_password=current_password, new_password=new_password)

        return cls(None, change, workspace_name=workspace_name, on_password_changed=on_password_changed, parent=parent)

    def __init__(self, account, save_profile, *, workspace_name="", on_password_changed=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Profile settings" if account else "FlowPilot — Change workspace password")
        self.setFixedWidth(460)
        self.account = account
        self._save_profile = save_profile
        self._password_changed = on_password_changed
        self.remember_failed = False
        self._photo = account.avatar_png if account else b""
        self.job = BackgroundJob(self)
        self.job.finished.connect(self._completed)

        body = QVBoxLayout(self)
        body.setContentsMargins(22, 20, 22, 20)
        body.setSpacing(16)
        body.setSizeConstraints(QLayout.SizeConstraint.SetDefaultConstraint, QLayout.SizeConstraint.SetFixedSize)
        if account is not None:
            self._add_header(body, account)
        else:
            body.addWidget(text_label(workspace_name or "Change password", "heading"))
        self._add_fields(body, account, workspace_name)

    def _add_header(self, body, account):
        header = QHBoxLayout()
        header.setSpacing(16)
        self.preview = QLabel()
        self.preview.setAccessibleName("Profile picture preview")
        self.preview.setFixedSize(76, 76)
        header.addWidget(self.preview)
        identity = QVBoxLayout()
        title = text_label(f"{account.username}  ·  {account.role.title()}", "strong")
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        title.setWordWrap(True)
        identity.addWidget(title)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.choose = button("Choose file…")
        self.choose.setToolTip("Choose a JPG or PNG up to 20 MB. The center square will be used.")
        self.choose.clicked.connect(self._pick_photo)
        self.camera = button("Camera…")
        self.camera.setAccessibleName("Take a profile photo with the camera")
        self.camera.setToolTip("Open a live camera preview and take a photo.")
        self.camera.clicked.connect(self._take_photo)
        self.remove = button("Remove")
        self.remove.setAccessibleName("Remove profile photo")
        self.remove.clicked.connect(lambda: self._set_photo(b""))
        actions.addWidget(self.choose)
        actions.addWidget(self.camera)
        actions.addWidget(self.remove)
        actions.addStretch()
        identity.addLayout(actions)
        header.addLayout(identity, 1)
        body.addLayout(header)
        for action in (self.choose, self.camera, self.remove):
            action.setAutoDefault(False)

    def _add_fields(self, body, account, workspace_name):
        self.form = QFormLayout()
        self.form.setVerticalSpacing(10)
        self.form.setHorizontalSpacing(16)
        self.form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        if account is not None:
            self.name = QLineEdit(account.display_name)
            self.name.setAccessibleName("Display name")
            self.name.setPlaceholderText(account.username)
            self.name.setMaxLength(MAX_DISPLAY_NAME)
            self.email = QLineEdit(account.email)
            self.email.setAccessibleName("Recovery email")
            self.email.setMaxLength(254)
            self.email.setPlaceholderText("Optional")
        self.change_password = QCheckBox("Change password")
        target = f"“{workspace_name}”" if workspace_name else "this workspace"
        scope = (f"Your new password applies only to {target}. "
                 "To open another workspace, sign in with its existing password.")
        # Give Qt break points in long workspace codes without changing the accessible name.
        self.password_scope = text_label(re.sub(r"\S{24}(?=\S)", r"\g<0>" + "\u200b", scope), "muted")
        self.password_scope.setWordWrap(True)
        self.change_password.setAccessibleDescription(scope)
        self.current = PasswordField("Current password")
        self.password = PasswordField("New password")
        self.password.setPlaceholderText("10–256 characters")
        self.confirm = PasswordField("Confirm new password")
        if account is not None:
            self.form.addRow("Display name", self.name)
            self.form.addRow("Recovery email", self.email)
            self.form.addRow("", self.change_password)
        else:
            self.change_password.setParent(self)
            self.change_password.hide()
            self.change_password.setChecked(True)
        self.form.addRow(self.password_scope)
        self.form.addRow("Current password", self.current)
        self.form.addRow("New password", self.password)
        self.form.addRow("Confirm password", self.confirm)
        body.addLayout(self.form)
        self.feedback = text_label()
        self.feedback.setObjectName("errorText")
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        body.addWidget(self.feedback)
        footer = QHBoxLayout()
        footer.addStretch()
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.save = button("Save changes", primary=True)
        self.save.clicked.connect(self._submit)
        cancel.setAutoDefault(False)
        self.save.setDefault(True)
        footer.addWidget(cancel)
        footer.addWidget(self.save)
        body.addLayout(footer)
        if account is None:
            self.current.setFocus()
            return
        self.name.textChanged.connect(self._refresh_preview)
        self.email.textChanged.connect(self._refresh_fields)
        self.change_password.toggled.connect(self._refresh_fields)
        self._refresh_preview()
        self._refresh_fields()
        self.name.setFocus()

    def _refresh_preview(self):
        name = self.name.text().strip() or self.account.username
        self.preview.setPixmap(avatar_pixmap(name, self._photo, self.preview.width()))
        self.remove.setEnabled(bool(self._photo))
        self._refresh_save()

    def _refresh_fields(self):
        change = self.change_password.isChecked()
        for field, required in ((self.current, change or self.email.text().strip() != self.account.email),
                                (self.password, change), (self.confirm, change)):
            self.form.setRowVisible(field, required)
            if not required:
                field.clear()
                field.mask()
        self._refresh_save()

    def _changes(self):
        if self.account is None:
            return {}
        fields = {"display_name": self.name.text().strip(), "email": self.email.text().strip(),
                  "avatar_png": self._photo}
        return {key: value for key, value in fields.items() if value != getattr(self.account, key)}

    def _refresh_save(self):
        self.feedback.hide()
        self.save.setEnabled(bool(self._changes()) or self.change_password.isChecked())

    def _error(self, message):
        self.feedback.setText(message)
        self.feedback.show()

    def _pick_photo(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Choose a profile photo", "", "Photos (*.jpg *.jpeg *.png)")
        if filename:
            try:
                self._set_photo(profile_png(filename, MAX_AVATAR_SIDE))
            except (OSError, ValueError) as error:
                self._error(str(error))

    def _take_photo(self):
        self.feedback.hide()
        try:
            image = capture_photo(self)
            if image is not None:
                self._set_photo(profile_image_png(image, MAX_AVATAR_SIDE))
        except (RuntimeError, ValueError) as error:
            self._error(str(error))

    def _set_photo(self, png):
        self._photo = png
        self._refresh_preview()

    def _submit(self):
        if self.job.running:
            return
        changes = self._changes()
        if self.change_password.isChecked():
            if self.password.text() != self.confirm.text():
                self._error("The new passwords do not match.")
                self.confirm.setFocus()
                return
            if not self.password.text():
                self._error("Enter a new password.")
                return
            changes["new_password"] = self.password.text()
        if "email" in changes or "new_password" in changes:
            if not self.current.text():
                self._error("Enter your current password to confirm this change.")
                self.current.setFocus()
                return
            changes["current_password"] = self.current.text()
        self.feedback.hide()
        self.setEnabled(False)
        self.save.setText("Saving…")
        self.job.start(partial(self._save_profile, **changes))

    def _completed(self, account, error):
        self.setEnabled(True)
        self.save.setText("Save changes")
        if error is not None:
            self._error(str(error))
            return
        self.account = account
        if self.change_password.isChecked() and self._password_changed is not None:
            try:
                self._password_changed(account.username, self.password.text())
            except OSError:
                self.remember_failed = True
        self.accept()

    def reject(self):
        """! Avoid leaving while the server commits a new password."""
        if self.isEnabled():
            super().reject()

    def done(self, result):
        """! Clear secrets on acceptance, cancellation or forced session expiry."""
        for field in (self.current, self.password, self.confirm):
            field.setText("")
        super().done(result)
