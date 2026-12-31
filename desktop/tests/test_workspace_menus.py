import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QMimeData, QPoint, QPointF, QSettings, QTimer, Qt
from PySide6.QtGui import QContextMenuEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit, QListWidget, QMenu, QMessageBox, QPushButton, QTabWidget

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.core import JsonWorkspaceRepository, apply_action
from flowpilot_desktop.dialogs import WorkspaceSettingsDialog
from flowpilot_desktop.views.list_view import ListView
from flowpilot_desktop.views.projects_view import ProjectsView
from tests.test_core import seed_data, work_item


class WorkspaceMenuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="flowpilot-menus-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.seed = self.folder / "seed.json"
        self.seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.bundle = self.folder / "portable.json"

    def window(self, name):
        repo = JsonWorkspaceRepository(self.folder / f"{name}.json", self.seed)
        settings = QSettings(str(self.folder / f"{name}.ini"), QSettings.Format.IniFormat)
        window = WorkspaceWindow(repo, settings=settings)
        self.addCleanup(window.close)
        return window

    def menu_action(self, window, menu_name, action_name):
        menu = next((item.menu() for item in window.menuBar().actions()
                     if item.text().replace("&", "") == menu_name), None)
        self.assertIsNotNone(menu, f"{menu_name} menu is missing")
        action = next((item for item in menu.actions()
                       if item.text().replace("&", "").rstrip("….") == action_name), None)
        self.assertIsNotNone(action, f"{action_name} action is missing")
        self.assertTrue(action.isEnabled())
        return action

    def export(self, window, destination=None):
        with patch("flowpilot_desktop.app.QFileDialog.getSaveFileName",
                   return_value=(str(destination or self.bundle), "")):
            self.menu_action(window, "File", "Export").trigger()

    def import_file(self, window, confirmation=QMessageBox.StandardButton.Yes, *, expect_warning=False):
        warnings = []

        def capture_warning(dialog):
            warnings.append(dialog.text())
            return QMessageBox.StandardButton.Ok

        with patch("flowpilot_desktop.app.QFileDialog.getOpenFileName", return_value=(str(self.bundle), "")), \
                patch("flowpilot_desktop.app.QMessageBox.question", return_value=confirmation), \
                patch("flowpilot_desktop.app.QMessageBox.exec", new=capture_warning):
            self.menu_action(window, "File", "Import").trigger()
        self.assertEqual(bool(warnings), expect_warning, "\n".join(warnings))

    def project_row(self, tree, title):
        rows = tree.findItems(title, Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive, 0)
        self.assertEqual(len(rows), 1)
        return rows[0]

    def branch_point(self, tree, title):
        rect = tree.visualItemRect(self.project_row(tree, title))
        return QPoint(rect.left() - tree.indentation() // 2, rect.center().y())

    def add_point(self, tree, title):
        """! Hit the leading edge inside the name cell, separate from the arrow."""
        row = self.project_row(tree, title)
        rect = tree.visualRect(tree.indexFromItem(row, 0))
        return QPoint(rect.left() + 10, rect.center().y())

    def tree_context_action(self, tree, title, command):
        point = tree.visualItemRect(self.project_row(tree, title)).center()
        actions = {}

        def choose():
            menu = self.app.activePopupWidget()
            if not isinstance(menu, QMenu):
                return
            available = {action.text(): action for action in menu.actions()}
            actions.update({label: action.isEnabled() for label, action in available.items()})
            action = available.get(command)
            if action is not None and action.isEnabled():
                QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
            else:
                menu.close()

        timer = QTimer(tree)
        timer.setSingleShot(True)
        timer.timeout.connect(choose)
        timer.start(0)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, tree.viewport().mapToGlobal(point))
        self.app.sendEvent(tree.viewport(), event)
        timer.stop()
        return actions

    def drop_tree_item(self, tree, mime_type, source, target, *, modifiers=Qt.KeyboardModifier.NoModifier, upper_edge=False):
        class InternalDrop(QDropEvent):
            def source(self):
                return tree

        mime = QMimeData()
        mime.setData(mime_type, source.encode("utf-8"))
        rect = tree.visualItemRect(self.project_row(tree, target))
        point = rect.center()
        if upper_edge:
            point.setY(rect.top() + 1)
        event = InternalDrop(
            QPointF(point), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton, modifiers,
        )
        tree.dropEvent(event)
        return event.isAccepted()

    def test_theme_and_view_menus_restore_the_selected_workspace_preferences(self):
        window = self.window("prefs")
        for menu in ("File", "Edit", "View", "Help", "Support", "Theme"):
            self.assertIn(menu, [item.text().replace("&", "") for item in window.menuBar().actions()])
        window.open_project("second")
        self.menu_action(window, "View", "Board").trigger()
        self.menu_action(window, "Theme", "Dark").trigger()
        window.close()

        reopened = self.window("prefs")
        self.assertTrue(self.menu_action(reopened, "Theme", "Dark").isChecked())
        self.assertTrue(self.menu_action(reopened, "View", "Board").isChecked())
        self.assertEqual(reopened.heading.text(), "Second")

    def test_assignee_editor_saves_contact_fields_and_prefills_them_on_reopen(self):
        window = self.window("assignee-editor")
        settings = WorkspaceSettingsDialog(window.snapshot, window._dialog_dispatch(), parent=window)
        self.addCleanup(settings.close)
        settings.show()
        tabs = settings.findChild(QTabWidget)
        tabs.setCurrentIndex(2)
        pane = tabs.currentWidget()
        self.assertEqual(tabs.tabText(tabs.currentIndex()), "Assignees")
        add = next(button for button in pane.findChildren(QPushButton) if button.text() == "Add assignee")
        labels = ("EMP Code", "Mobile No.", "Email ID")
        details = dict(zip(labels, ("00042", "+91 90000 00000", "avery@example.test")))

        def use_editor(trigger, changes, *, name=None):
            initial = {}

            def fill():
                editor = self.app.activeModalWidget()
                if not isinstance(editor, QDialog) or editor is settings:
                    return
                try:
                    fields = {field.accessibleName(): field for field in editor.findChildren(QLineEdit)}
                    initial.update({label: fields[label].text() for label in labels if label in fields})
                    if len(initial) != len(labels):
                        return
                    if name is not None:
                        editor.name.setText(name)
                    for label, value in changes.items():
                        fields[label].setText(value)
                    editor.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
                finally:
                    if editor.isVisible():
                        editor.done(QDialog.DialogCode.Rejected)

            timer = QTimer(settings)
            timer.setSingleShot(True)
            timer.timeout.connect(fill)
            timer.start(0)
            trigger.click()
            timer.stop()
            return initial

        self.assertEqual(use_editor(add, details, name="New teammate"), dict.fromkeys(labels, ""))
        pane.list.setCurrentRow(pane.list.count() - 1)
        self.assertEqual(use_editor(pane.edit_button, {"Mobile No.": ""}), details)
        member = next(item for item in window.repository.read()["members"] if item["name"] == "New teammate")
        self.assertEqual((member["employeeCode"], member.get("mobile", ""), member["email"]), ("00042", "", "avery@example.test"))

    def test_projects_tree_expands_children_and_opens_projects_only_on_double_click(self):
        snapshot = seed_data()
        snapshot["items"][1]["parentId"] = "epic"
        snapshot["items"].append(work_item("empty", "FP-6", "project", "first"))
        self.seed.write_text(json.dumps(snapshot), encoding="utf-8")
        window = self.window("navigation")
        window.show()
        self.app.processEvents()
        # Projects live in the main tree. Only the personal workspace picker belongs here.
        self.assertEqual(window.sidebar.findChildren(QListWidget), [window.sidebar.workspace_list])
        self.assertFalse(window.sidebar.workspace_list.isVisible())
        tree = window.views.list_view.tree

        QTest.mouseClick(window.sidebar.projects, Qt.MouseButton.LeftButton)
        projects = window.projects_view.project_list
        self.assertEqual(projects.topLevelItemCount(), 1)
        first = projects.topLevelItem(0)
        self.assertEqual(first.text(0), "First")
        self.assertTrue(first.icon(0).isNull())
        branch = self.branch_point(projects, "First")
        QTest.mouseClick(projects.viewport(), Qt.MouseButton.LeftButton, pos=branch)
        self.assertTrue(first.isExpanded())
        self.assertTrue(projects.visualItemRect(self.project_row(projects, "Epic")).isValid())
        self.assertEqual(window.heading.text(), "Projects")
        QTest.mouseClick(projects.viewport(), Qt.MouseButton.LeftButton, pos=branch)
        self.assertFalse(first.isExpanded())
        self.assertFalse(projects.visualItemRect(self.project_row(projects, "Epic")).isValid())

        for title, child_titles in (("First", ["Epic"]), ("Second", ["Peer"]), ("Empty", [])):
            with self.subTest(project=title):
                QTest.mouseClick(window.sidebar.projects, Qt.MouseButton.LeftButton)
                self.assertEqual(window.heading.text(), "Projects")
                self.assertFalse(tree.isVisible())
                projects = window.projects_view.project_list
                self.assertTrue(projects.isVisible())
                entry = self.project_row(projects, title)
                ancestor = entry.parent()
                while ancestor is not None:
                    ancestor.setExpanded(True)
                    ancestor = ancestor.parent()
                point = projects.visualItemRect(entry).center()
                QTest.mouseClick(projects.viewport(), Qt.MouseButton.LeftButton, pos=point)
                self.assertEqual(projects.currentItem(), entry)
                self.assertEqual(window.heading.text(), "Projects")
                QTest.mouseDClick(projects.viewport(), Qt.MouseButton.LeftButton, pos=point)
                self.assertEqual(window.heading.text(), title)
                self.assertTrue(window.sidebar.projects.isChecked())
                self.assertTrue(tree.isVisible())
                self.assertEqual(tree.topLevelItemCount(), 1)
                project = tree.topLevelItem(0)
                self.assertEqual(project.text(0), title)
                self.assertEqual([project.child(i).text(0) for i in range(project.childCount())], child_titles)
                if title == "First":
                    epic = project.child(0)
                    self.assertEqual([epic.child(i).text(0) for i in range(epic.childCount())], ["Nested"])

        QTest.mouseClick(window.sidebar.home, Qt.MouseButton.LeftButton)
        first = tree.topLevelItem(0)
        self.assertEqual(first.text(0), "First")
        self.assertEqual(first.child(0).child(0).text(0), "Second")

    def test_activity_to_project_reveals_the_project_row_after_scrolling_all_work(self):
        snapshot = seed_data()
        snapshot["items"].extend(work_item(f"task-{n}", f"FP-{n}", "task", "first") for n in range(10, 61))
        self.seed.write_text(json.dumps(snapshot), encoding="utf-8")
        window = self.window("scroll")
        window.resize(1100, 700)
        window.show()
        self.app.processEvents()
        tree = window.views.list_view.tree
        tree.scrollToBottom()
        self.assertGreater(tree.verticalScrollBar().value(), 0)

        QTest.mouseClick(window.sidebar.activity, Qt.MouseButton.LeftButton)
        self.assertFalse(tree.isVisible())
        QTest.mouseClick(window.sidebar.projects, Qt.MouseButton.LeftButton)
        projects = window.projects_view.project_list
        first = projects.visualItemRect(projects.topLevelItem(0)).center()
        QTest.mouseDClick(projects.viewport(), Qt.MouseButton.LeftButton, pos=first)
        self.app.processEvents()

        self.assertTrue(tree.isVisible())
        project = tree.topLevelItem(0)
        self.assertEqual(project.text(0), "First")
        self.assertTrue(tree.visualItemRect(project).intersects(tree.viewport().rect()))

    def test_opening_child_work_from_projects_keeps_the_expanded_folder(self):
        window = self.window("project-child-details")
        window.show()
        window.open_projects()
        self.app.processEvents()
        projects = window.projects_view.project_list
        first = self.project_row(projects, "First")
        first.setExpanded(True)
        window.reload()
        self.assertTrue(self.project_row(projects, "First").isExpanded())
        epic = self.project_row(projects, "Epic")
        opened_titles = []

        def inspect_item_dialog():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QDialog):
                try:
                    opened_titles.append(dialog.fields.title.text())
                finally:
                    dialog.done(QDialog.DialogCode.Rejected)

        timer = QTimer(window)
        timer.setSingleShot(True)
        timer.timeout.connect(inspect_item_dialog)
        timer.start(0)
        QTest.mouseDClick(projects.viewport(), Qt.MouseButton.LeftButton, pos=projects.visualItemRect(epic).center())
        timer.stop()
        self.assertEqual(opened_titles, ["Epic"])
        self.assertEqual(window.heading.text(), "Projects")

    def test_projects_context_move_up_and_down_reorders_roots_and_keeps_their_work(self):
        snapshot = seed_data()
        snapshot["items"].append(work_item("third", "FP-6", "project"))
        snapshot["items"].append(work_item("standalone", "FP-7", "task"))
        self.seed.write_text(json.dumps(snapshot), encoding="utf-8")
        window = self.window("reorder-projects")
        window.show()
        window.open_projects()
        tree = window.projects_view.project_list
        self.app.processEvents()

        down = self.tree_context_action(tree, "Second", "Move Down")
        self.assertTrue(down.get("Move Down"))
        self.assertEqual([tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())], ["First", "Third", "Second"])
        boundary = self.tree_context_action(tree, "Second", "Move Down")
        self.assertIs(boundary.get("Move Down"), False)
        up = self.tree_context_action(tree, "Second", "Move Up")
        self.assertTrue(up.get("Move Up"))
        saved = window.repository.read()
        roots = [item["id"] for item in saved["items"] if item["parentId"] is None]
        self.assertEqual(roots, ["first", "second", "third", "standalone"])
        self.assertEqual(next(item["parentId"] for item in saved["items"] if item["id"] == "peer"), "second")

    def test_list_plus_creates_a_child_under_the_clicked_leaf_and_reveals_it(self):
        window = self.window("list-child")
        window.show()
        window.open_project("first")
        tree = window.views.list_view.tree
        self.app.processEvents()
        tree.setCurrentItem(tree.topLevelItem(0))
        fixed_parents = []

        def save_child():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QDialog):
                try:
                    fixed_parents.append(dialog.fields.parent_selector is None)
                    dialog.fields.title.setText("Follow-up")
                    dialog.save_button.click()
                finally:
                    if dialog.isVisible():
                        dialog.done(QDialog.DialogCode.Rejected)

        timer = QTimer(window)
        timer.setSingleShot(True)
        timer.timeout.connect(save_child)
        timer.start(0)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=self.add_point(tree, "Nested"))
        timer.stop()
        self.assertEqual(fixed_parents, [True])
        child, = [item for item in window.repository.read()["items"] if item["title"] == "Follow-up"]
        self.assertEqual((child["parentId"], child["kind"]), ("nested", "subtask"))
        self.assertTrue(self.project_row(tree, "Nested").isExpanded())
        self.assertTrue(tree.visualItemRect(self.project_row(tree, "Follow-up")).isValid())

    def test_list_plus_works_at_every_depth_and_preserves_expand_arrows(self):
        view = ListView()
        self.addCleanup(view.close)
        items = [*seed_data()["items"], work_item("empty", "FP-6", "project")]
        by_id = {item["id"]: item for item in items}
        view.refresh(items, by_id, {}, {})
        view.resize(1000, 400)
        view.show()
        self.app.processEvents()
        tree = view.tree
        requests = []
        view.item_child_requested.connect(requests.append)

        def click(title):
            QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=self.add_point(tree, title))

        plus = self.add_point(tree, "Empty")
        label = tree.visualItemRect(self.project_row(tree, "Empty")).center()
        QTest.mousePress(tree.viewport(), Qt.MouseButton.LeftButton, pos=plus)
        QTest.mouseRelease(tree.viewport(), Qt.MouseButton.LeftButton, pos=label)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=label)
        self.assertEqual(requests, [])
        click("Empty")
        click("First")
        click("Epic")
        click("Nested")
        self.assertEqual(requests, ["empty", "first", "epic", "nested"])
        arrow = self.branch_point(tree, "First")
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
        click("First")
        self.assertFalse(self.project_row(tree, "First").isExpanded())
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
        self.assertTrue(self.project_row(tree, "First").isExpanded())
        view.refresh([by_id["first"], by_id["empty"]], by_id, {}, {})
        click("First")  # Its children are hidden by the filter.
        view.set_editable(False)
        click("Empty")
        click("First")
        self.assertEqual(requests, ["empty", "first", "epic", "nested", "first", "first"])

    def test_plus_adds_a_subproject_under_a_collapsed_parent_in_both_trees(self):
        for view in ("list", "projects", "open-project"):
            with self.subTest(view=view):
                window = self.window("add-subproject-" + view)
                window.show()
                if view == "projects":
                    window.open_projects()
                    tree = window.projects_view.project_list
                else:
                    if view == "open-project":
                        window.open_project("first")
                    else:
                        window.open_home()
                    tree = window.views.list_view.tree
                self.project_row(tree, "First").setExpanded(True)
                self.project_row(tree, "Epic").setExpanded(False)
                self.app.processEvents()
                fixed_parents = []

                def save_project():
                    dialog = self.app.activeModalWidget()
                    if not isinstance(dialog, QDialog):
                        return
                    try:
                        fixed_parents.append(dialog.fields.parent_selector is None)
                        dialog.fields.kind.setCurrentIndex(dialog.fields.kind.findData("project"))
                        dialog.fields.title.setText("New subproject")
                        dialog.save_button.click()
                    finally:
                        if dialog.isVisible():
                            dialog.done(QDialog.DialogCode.Rejected)

                timer = QTimer(window)
                timer.setSingleShot(True)
                timer.timeout.connect(save_project)
                timer.start(0)
                QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=self.add_point(tree, "Epic"))
                timer.stop()
                self.assertEqual(fixed_parents, [True])
                saved = window.repository.read()
                child, = [item for item in saved["items"] if item["title"] == "New subproject"]
                self.assertEqual((child["kind"], child["parentId"]), ("project", "epic"))
                if view == "open-project":
                    self.assertIn("Projects", window.statusBar().currentMessage())
                    window.open_projects()
                    tree = window.projects_view.project_list
                    tree.expandAll()
                self.assertTrue(self.project_row(tree, "Epic").isExpanded())
                self.assertTrue(tree.visualItemRect(self.project_row(tree, "New subproject")).isValid())
                self.assertEqual(self.project_row(tree, "Nested").parent(), self.project_row(tree, "Epic"))
                window.close()

    def test_deep_plus_remains_reachable_in_narrow_trees(self):
        items = [work_item(f"level {i}", f"FP-{i+1}", "project", f"level {i-1}" if i else None)
                 for i in range(22)]
        by_id = {item["id"]: item for item in items}
        listing = ListView()
        projects = ProjectsView()
        for view, tree, width in ((listing, listing.tree, 850), (projects, projects.project_list, 330)):
            with self.subTest(view=tree.accessibleName()):
                self.addCleanup(view.close)
                view.resize(width, 500)
                if view is listing:
                    view.refresh(items, by_id, {}, {})
                else:
                    view.refresh(items, by_id)
                view.show()
                tree.expandAll()
                last = self.project_row(tree, "Level 21")
                tree.scrollToItem(last)
                self.app.processEvents()
                bar = tree.horizontalScrollBar()
                self.assertGreater(bar.maximum(), 0)
                bar.setValue(bar.maximum())
                point = self.add_point(tree, "Level 21")
                self.assertTrue(tree.viewport().rect().contains(point))
                requests = []
                view.item_child_requested.connect(requests.append)
                QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
                self.assertEqual(requests, ["level 21"])

    def test_list_context_move_down_reorders_work_under_the_same_parent(self):
        snapshot = seed_data()
        snapshot["items"].append(work_item("sibling", "FP-6", "task", "first"))
        self.seed.write_text(json.dumps(snapshot), encoding="utf-8")
        window = self.window("reorder-work")
        window.show()
        window.open_project("first")
        tree = window.views.list_view.tree
        self.app.processEvents()

        actions = self.tree_context_action(tree, "Epic", "Move Down")
        self.assertIs(actions.get("Move Up"), False)
        self.assertTrue(actions.get("Move Down"))
        first = tree.topLevelItem(0)
        self.assertEqual([first.child(i).text(0) for i in range(first.childCount())], ["Sibling", "Epic"])
        self.assertEqual(first.child(1).child(0).text(0), "Nested")

    def test_projects_page_restores_after_restart_and_import_and_exits_via_view_menu(self):
        window = self.window("directory")
        self.menu_action(window, "View", "Projects").trigger()
        window.close()
        reopened = self.window("directory")
        self.assertEqual(reopened.heading.text(), "Projects")
        self.assertTrue(reopened.sidebar.projects.isChecked())
        self.assertTrue(self.menu_action(reopened, "View", "Projects").isChecked())
        self.export(reopened)

        destination = self.window("directory_destination")
        self.import_file(destination)
        self.assertEqual(destination.heading.text(), "Projects")
        self.menu_action(destination, "View", "List").trigger()
        self.assertEqual(destination.heading.text(), "All work")
        self.assertTrue(destination.sidebar.home.isChecked())

    def test_saves_render_only_the_open_tab_and_other_tabs_catch_up_when_opened(self):
        window = self.window("lazy_tabs")
        views = window.views
        others = (views.board_view, views.timeline_view, views.activity_view)
        patches = [patch.object(view, "refresh", wraps=view.refresh) for view in others]
        renders = [item.start() for item in patches]
        for item in patches:
            self.addCleanup(item.stop)
        window.dispatch({"type": "updateItem", "id": "first", "patch": {"title": "Renamed"}})
        self.assertEqual([render.call_count for render in renders], [0, 0, 0])
        self.assertTrue(views.list_view.tree.findItems("Renamed", Qt.MatchFlag.MatchExactly))
        for view, render in zip(others, renders):
            views.setCurrentWidget(view)
            render.assert_called_once()
        self.assertIn("Renamed", [card.item(row).text() for card in views.board_view.findChildren(QListWidget)
                                  for row in range(card.count())])
        self.assertTrue(views.timeline_view.tree.findItems(
            "Renamed", Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive))
        self.assertEqual(views.activity_view.tree.topLevelItem(0).text(1), "Renamed")

    def test_project_charts_keep_scope_and_restore_the_saved_timeline(self):
        window = self.window("charts")
        window.dispatch({"type": "saveStatus", "name": "Paused", "color": "#4e5a77"})
        window.open_project("first")
        self.menu_action(window, "View", "Gantt").trigger()
        self.assertIs(window.views.currentWidget(), window.views.timeline_view)
        self.assertEqual(json.loads(window.settings.value("desktopPreferences"))["view"], "timeline")
        window.close()

        reopened = self.window("charts")
        self.assertEqual(reopened.heading.text(), "First")
        self.assertTrue(self.menu_action(reopened, "View", "Gantt").isChecked())
        reopened.filters.status.setCurrentIndex(reopened.filters.status.findText("Paused"))
        with patch.object(reopened.views.pert_view, "refresh", wraps=reopened.views.pert_view.refresh) as render:
            self.menu_action(reopened, "View", "PERT").trigger()
        self.assertIs(reopened.views.currentWidget(), reopened.views.pert_view)
        self.assertTrue(reopened.filters.isHidden())
        items, by_id = render.call_args.args
        self.assertEqual([item["id"] for item in items], ["epic", "nested"])
        self.assertIn("peer", by_id)

    def test_dropping_projects_and_child_items_persists_the_new_parent_and_blocks_cycles(self):
        window = self.window("project-drag")
        window.show()
        window.open_projects()
        self.app.processEvents()
        projects = window.projects_view.project_list

        def drop(source, target, *, modifiers=Qt.KeyboardModifier.NoModifier):
            return self.drop_tree_item(projects, "application/x-flowpilot-project", source, target, modifiers=modifiers)

        self.assertTrue(drop("first", "Second"))
        reordered = window.repository.read()
        self.assertEqual([item["id"] for item in reordered["items"] if item["parentId"] is None], ["second", "first"])
        self.assertTrue(drop("first", "Second"))
        self.assertEqual([item["id"] for item in window.repository.read()["items"] if item["parentId"] is None], ["first", "second"])

        self.assertTrue(drop("second", "First", modifiers=Qt.KeyboardModifier.ShiftModifier))
        moved = window.repository.read()
        self.assertEqual(next(item["parentId"] for item in moved["items"] if item["id"] == "second"), "first")
        self.assertEqual(next(item["parentId"] for item in moved["items"] if item["id"] == "peer"), "second")
        self.assertEqual(window.heading.text(), "Projects")
        first = self.project_row(projects, "First")
        second = self.project_row(projects, "Second")
        self.assertEqual(second.parent(), first)
        self.assertTrue(first.isExpanded())
        self.assertFalse(drop("first", "Second"))
        self.assertEqual(window.repository.read(), moved)

        second.setExpanded(True)
        self.assertTrue(drop("peer", "Epic"))
        moved_child = window.repository.read()
        self.assertEqual(next(item["parentId"] for item in moved_child["items"] if item["id"] == "peer"), "epic")
        self.assertFalse(drop("epic", "Peer"))
        self.assertEqual(window.repository.read(), moved_child)
        self.assertTrue(drop("second", "Epic", modifiers=Qt.KeyboardModifier.ShiftModifier))
        self.assertEqual(next(item["parentId"] for item in window.repository.read()["items"] if item["id"] == "second"), "epic")

    def test_list_drop_onto_a_sibling_reorders_and_keeps_upper_edge_insertion(self):
        snapshot = seed_data()
        snapshot["items"].extend([
            work_item("sibling", "FP-6", "task", "first"),
            work_item("last", "FP-7", "task", "first"),
        ])
        self.seed.write_text(json.dumps(snapshot), encoding="utf-8")
        window = self.window("list-drag-order")
        window.show()
        window.open_project("first")
        tree = window.views.list_view.tree
        self.app.processEvents()
        mime_type = "application/x-flowpilot-desktop-tree-item"

        def sibling_order():
            return [item["id"] for item in window.repository.read()["items"] if item["parentId"] == "first"]

        self.assertTrue(self.drop_tree_item(tree, mime_type, "epic", "Last"))
        self.assertEqual(sibling_order(), ["sibling", "last", "epic"])
        self.assertTrue(self.drop_tree_item(tree, mime_type, "epic", "Sibling"))
        self.assertEqual(sibling_order(), ["epic", "sibling", "last"])
        self.assertTrue(self.drop_tree_item(tree, mime_type, "epic", "Last", upper_edge=True))
        self.assertEqual(sibling_order(), ["sibling", "epic", "last"])

    def test_projects_blank_space_menu_creates_a_root_project(self):
        for populated in (True, False):
            with self.subTest(populated=populated):
                snapshot = seed_data()
                if not populated:
                    snapshot["items"] = []
                    snapshot["activity"] = []
                self.seed.write_text(json.dumps(snapshot), encoding="utf-8")
                window = self.window(f"projects-blank-{populated}")
                window.show()
                window.open_projects()
                pane = window.projects_view
                tree = pane.project_list
                surface = tree.viewport() if populated else pane.empty_message
                if populated:
                    tree.setCurrentItem(tree.topLevelItem(0))
                self.app.processEvents()

                point = QPoint(surface.width() // 2, surface.height() - 10)
                if populated:
                    self.assertIsNone(tree.itemAt(point))
                actions = []
                title = "Project from blank space"

                def fill_project_dialog():
                    dialog = self.app.activeModalWidget()
                    if isinstance(dialog, QDialog):
                        try:
                            dialog.fields.title.setText(title)
                            dialog.save_button.click()
                        finally:
                            if dialog.isVisible():
                                dialog.done(QDialog.DialogCode.Rejected)

                def choose_create_project():
                    menu = self.app.activePopupWidget()
                    if not isinstance(menu, QMenu):
                        return
                    actions.extend(action.text() for action in menu.actions())
                    create = next((action for action in menu.actions() if action.text() == "Create project"), None)
                    if create is None:
                        menu.close()
                        return
                    QTimer.singleShot(0, fill_project_dialog)
                    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(create).center())

                timer = QTimer(window)
                timer.setSingleShot(True)
                timer.timeout.connect(choose_create_project)
                timer.start(0)
                event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, surface.mapToGlobal(point))
                self.app.sendEvent(surface, event)
                timer.stop()

                self.assertIn("Create project", actions)
                project, = [item for item in window.repository.read()["items"] if item["title"] == title]
                self.assertEqual((project["parentId"], project["kind"]), (None, "project"))
                self.assertEqual(window.heading.text(), "Projects")
                self.assertIsNone(self.project_row(tree, title).parent())
                window.close()

    def test_projects_context_menu_creates_a_child_under_the_clicked_subtask(self):
        window = self.window("project-child")
        window.show()
        window.open_projects()
        self.app.processEvents()
        projects = window.projects_view.project_list
        first = projects.topLevelItem(0)
        projects.setCurrentItem(first)
        first.setExpanded(True)
        self.project_row(projects, "Epic").setExpanded(True)
        point = projects.visualItemRect(self.project_row(projects, "Nested")).center()
        menu_entries = []
        fixed_parents = []

        def fill_child_dialog():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, QDialog):
                return
            try:
                fixed_parents.append(dialog.fields.parent_selector is None)
                dialog.fields.title.setText("Project follow-up")
                dialog.save_button.click()
            finally:
                if dialog.isVisible():
                    dialog.done(QDialog.DialogCode.Rejected)

        def choose_child_action():
            menu = self.app.activePopupWidget()
            if not isinstance(menu, QMenu):
                return
            actions = {action.text(): action for action in menu.actions()}
            menu_entries.extend(actions)
            action = actions.get("Add child item")
            if action is None:
                menu.close()
                return
            QTimer.singleShot(0, fill_child_dialog)
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())

        timer = QTimer(window)
        timer.setSingleShot(True)
        timer.timeout.connect(choose_child_action)
        timer.start(0)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, projects.viewport().mapToGlobal(point))
        self.app.sendEvent(projects.viewport(), event)
        timer.stop()

        self.assertIn("Add child item", menu_entries)
        self.assertEqual(fixed_parents, [True])
        child, = [item for item in window.repository.read()["items"] if item["title"] == "Project follow-up"]
        self.assertEqual((child["parentId"], child["kind"]), ("nested", "subtask"))
        self.assertEqual(window.heading.text(), "Projects")

    def test_import_restores_workspace_and_display_and_backs_up_the_replaced_data(self):
        source = self.window("source")
        source.dispatch({"type": "updateWorkspace", "name": "Source team"})
        source.dispatch({"type": "saveStatus", "id": "todo", "name": "Queued", "color": "#112233"})
        source.dispatch({"type": "addComment", "id": "nested", "body": "Transfer this comment"})
        source.open_project("first")
        self.menu_action(source, "View", "Board").trigger()
        self.menu_action(source, "Theme", "Dark").trigger()
        source.filters.status.setCurrentIndex(1)
        self.export(source)

        destination = self.window("destination")
        previous = destination.repository.read()
        self.import_file(destination)
        imported = destination.repository.read()
        self.assertEqual(imported, {**source.repository.read(), "revision": previous["revision"] + 1})
        self.assertEqual(destination.heading.text(), "First")
        self.assertTrue(self.menu_action(destination, "View", "Board").isChecked())
        self.assertTrue(self.menu_action(destination, "Theme", "Dark").isChecked())
        self.assertEqual(destination.filters.values(), ("todo", "any", None, False))
        backup, = self.folder.glob("destination.json.before-import-*")
        self.bundle = backup
        self.import_file(destination)
        self.assertEqual(destination.repository.read(), {**previous, "revision": imported["revision"] + 1})

    def test_cancelling_or_importing_from_a_stale_window_preserves_the_destination(self):
        source = self.window("source")
        self.export(source)
        destination = self.window("destination")
        original = destination.repository.read()
        self.import_file(destination, QMessageBox.StandardButton.No)
        self.assertEqual(destination.repository.read(), original)

        concurrent = destination.repository.transact(
            original["revision"], lambda latest: apply_action(latest, {"type": "updateWorkspace", "name": "Concurrent"}),
        )
        self.import_file(destination, expect_warning=True)
        self.assertEqual(destination.repository.read(), concurrent)
        self.assertEqual(list(self.folder.glob("destination.json.before-import-*")), [])

    def test_import_persists_the_source_theme_over_another_windows_preference(self):
        source = self.window("source")
        self.export(source)
        destination = self.window("destination")
        other_window = self.window("destination")
        self.menu_action(other_window, "Theme", "Dark").trigger()
        self.import_file(destination)

        reopened = self.window("destination")
        self.assertTrue(self.menu_action(reopened, "Theme", "System").isChecked())

    def test_export_cannot_overwrite_the_active_workspace_json(self):
        window = self.window("workspace")
        original = window.repository.data_path.read_bytes()
        with patch("flowpilot_desktop.app.QMessageBox.exec"):
            self.export(window, window.repository.data_path)
        self.assertEqual(window.repository.data_path.read_bytes(), original)
