"""! Shared project note commands, formatting, transfer and LAN compatibility."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from flowpilot_desktop.collaboration import AccountStore, LanWorkspaceHost, RemoteWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError, validate_snapshot
from flowpilot_desktop.core.line_selection import level_change, note_changes, revise_lines
from flowpilot_desktop.core.note_styles import edited_ranges, validate_styles
from flowpilot_desktop.core.transfer import export_workspace, read_workspace_export
from flowpilot_desktop.git_sync.snapshot import WorkspaceSnapshot
from tests.test_core import TIMESTAMP, perform, seed_data


def span(line, start, end, **formatting):
    return {"line": line, "start": start, "end": end, **formatting}


def pending(snapshot, command, **params):
    """! Send the same commands used by the normal notes view to the other list."""
    return perform(snapshot, command, id="first", noteField="pendingTasks", **params)


class ProjectNoteTests(unittest.TestCase):
    def test_single_insertion_on_long_repetitive_line_preserves_the_styled_suffix(self):
        line = "1234567890" * 30
        spans = [span(0, 250, 255, italic=True)]
        changed = line[:60] + "Changed" + line[60:]
        self.assertEqual(list(edited_ranges(line, changed, spans, 0)), [span(0, 257, 262, italic=True)])

    def test_pending_and_progress_use_independent_import_and_undo_scopes(self):
        initial = seed_data()
        notes = [{"sourceId": "github:1", "body": "Review", "noteDate": "2026-12-23"}]
        progress = perform(initial, "importComments", id="first", comments=notes)
        self.assertNotIn("pendingTasks", progress["items"][0])
        both = pending(progress, "importComments", comments=notes)
        original = both["items"][0]["pendingTasks"]
        with self.assertRaisesRegex(WorkspaceError, "already been added"):
            pending(both, "importComments", comments=notes)
        formatted = [{**original[0], "styles": [span(0, 1, 3, italic=True, color="#bA3210")]}]
        changed = pending(both, "changeComments", changes=note_changes(original, formatted))
        self.assertEqual(changed["items"][0]["pendingTasks"], formatted)
        deleted = pending(changed, "changeComments", changes=note_changes(formatted, []))
        restored = pending(deleted, "changeComments", changes=note_changes([], formatted))
        self.assertEqual(restored["items"][0]["pendingTasks"], changed["items"][0]["pendingTasks"])
        reverted = pending(restored, "changeComments", changes=note_changes(formatted, original))
        self.assertEqual(reverted["items"][0]["pendingTasks"], both["items"][0]["pendingTasks"])
        formatted[0]["styles"][0]["end"] = 200
        for snapshot in (both, changed, deleted, restored, reverted):
            validate_snapshot(snapshot)
            self.assertEqual(snapshot["items"][0]["comments"], progress["items"][0]["comments"])
            self.assertNotIn("Review", str(snapshot["activity"]))
        self.assertEqual(initial, seed_data())

    def test_reject_invalid_fields_and_pending_commands_on_non_projects(self):
        initial = seed_data()
        for item, field in (("first", "documentLinks"), ("first", ""), ("first", []), ("first", None),
                            ("nested", "pendingTasks")):
            with self.subTest(field=field), self.assertRaises(WorkspaceError):
                perform(initial, "addComment", id=item, body="Review", noteField=field)
        for records in (None, {}, [{"body": "missing identity"}], [{"id": "test", "body": "missing date"}]):
            initial["items"][0]["pendingTasks"] = records
            with self.assertRaises(WorkspaceError):
                validate_snapshot(initial)

    def test_ranges_count_unicode_exclude_markers_and_are_validated_on_every_write(self):
        body = "1. 📌BC\r\n\t- [ ] Z"
        valid = span(0, 0, 3, color="#aA1122", bold=True, italic=True)
        validate_styles(body, [valid, span(1, 0, 1, bold=True)])
        self.assertEqual(list(edited_ranges("", "a", [], 0)), [])
        self.assertEqual(list(edited_ranges("a", "", [span(0, 0, 1, bold=True)], 0)), [])
        for invalid in (None, {}, [None], [{}], [span(0, 0, 3)], [valid, valid], [valid, span(0, 2, 3, bold=True)],
                        [span(1, 0, 1, bold=True), valid], [span(0, 0, 4, bold=True)], [span(1, 0, 2, bold=True)],
                        [span(True, 0, 1, italic=True)], [span(0, True, 2, bold=True)], [span(0, 0, 1.0, bold=True)],
                        [span(0, -1, 1, bold=True)], [span(2, 0, 1, bold=True)], [span(0, 1, 1, bold=True)],
                        [span(0, 0, 1, italic=False)], [span(0, 0, 1, bold=1)], [span(0, 0, 1, color="red")],
                        [{**valid, "html": "<b>"}]):
            with self.subTest(invalid=invalid):
                original = {"id": "note", "createdAt": TIMESTAMP, "body": body}
                malformed = {**original, "styles": invalid}
                seed = seed_data()
                seed["items"][0]["pendingTasks"] = [original]
                with self.assertRaises(WorkspaceError):
                    pending(seed, "addComment", body=body, styles=invalid)
                with self.assertRaises(WorkspaceError):
                    pending(seed, "changeComments", changes=note_changes([original], [malformed]))
                with self.assertRaises(WorkspaceError):
                    pending(seed_data(), "changeComments", changes=note_changes([], [malformed]))
                for field in ("pendingTasks", "comments"):
                    snapshot = seed_data()
                    snapshot["items"][0][field] = [malformed]
                    with self.assertRaises(WorkspaceError) as result:
                        validate_snapshot(snapshot)
                    self.assertEqual(result.exception.code, "invalid_snapshot")

    def test_styles_follow_branch_reorder_duplicate_labels_and_cross_project_move(self):
        styles = [span(0, 0, 4, bold=True), span(1, 0, 3, color="#123456"), span(2, 0, 4, italic=True)]
        initial = pending(seed_data(), "addComment", body="1. Same\n\t1.1. One\n2. Same", styles=styles)
        key = initial["items"][0]["pendingTasks"][0]["id"]
        shifted = pending(initial, "reorderCommentLine", commentId=key, line=0, toLine=2)
        note, = shifted["items"][0]["pendingTasks"]
        self.assertEqual(note["body"], "1. Same\n2. Same\n\t2.1. One")
        self.assertEqual(note["styles"], [span(0, 0, 4, italic=True), span(1, 0, 4, bold=True),
                                          span(2, 0, 3, color="#123456")])
        moved = pending(shifted, "moveCommentLine", commentId=key, line=1, projectId="second")
        validate_snapshot(moved)
        first, second = moved["items"][:2]
        self.assertEqual(first["comments"], [])
        self.assertEqual(second["comments"], [])
        self.assertEqual(first["pendingTasks"][0]["styles"], [span(0, 0, 4, italic=True),
                                                            span(1, 0, 3, color="#123456")])
        self.assertEqual(second["pendingTasks"][0]["styles"], [span(0, 0, 4, bold=True)])

    def test_inline_edit_tick_indent_insert_and_delete_carry_only_surviving_styles(self):
        styles = [span(0, 2, 4, bold=True), span(1, 0, 3, italic=True)]
        saved = pending(seed_data(), "addComment", body="a bc d\n- [ ] One", styles=styles)
        note_id = saved["items"][0]["pendingTasks"][0]["id"]
        edited = pending(saved, "editCommentLine", commentId=note_id, line=0, text="📌 a b+c d")
        ticked = pending(edited, "setCommentCheck", commentId=note_id, line=1, checked=True)
        original = ticked["items"][0]["pendingTasks"]
        self.assertEqual(original[0]["styles"], [span(0, 4, 7, bold=True), styles[1]])
        indented = pending(ticked, "changeComments", changes=level_change(original, [(note_id, 1)]))
        nested = indented["items"][0]["pendingTasks"]
        self.assertEqual(nested[0]["styles"], original[0]["styles"])
        inserted = revise_lines(nested, [(note_id, 0)], "new\nsecond", insert=True)
        self.assertEqual(inserted[0]["styles"], [span(0, 4, 7, bold=True), span(3, 0, 3, italic=True)])
        trimmed = revise_lines(inserted, [(note_id, i) for i in range(3)])
        self.assertEqual(trimmed[0]["styles"], [span(0, 0, 3, italic=True)])
        replaced = revise_lines(trimmed, [(note_id, 0)], "Reviewed")
        self.assertEqual(replaced[0]["styles"], [span(0, 0, 8, italic=True)])
        validate_snapshot(pending(indented, "changeComments", changes=note_changes(nested, replaced)))

    def test_explicit_inline_styles_can_only_replace_the_edited_line(self):
        rows = [span(0, 0, 3, italic=True), span(1, 0, 3, bold=True), span(2, 0, 3, color="#ab1234")]
        saved = perform(seed_data(), "addComment", id="first", body="abc\n- def\nghi", styles=rows)
        edit = {"id": "first", "line": 1, "commentId": saved["items"][0]["comments"][0]["id"], "text": "def💡"}
        for malformed in ([rows[0]], [span(1, 2, 5, italic=True)], [span(1, 2, 3, color="red")], None, 0):
            with self.assertRaises(WorkspaceError):
                perform(saved, "editCommentLine", **edit, lineStyles=malformed)
        replacement = span(1, 1, 4, italic=True, color="#990099")
        updated = perform(saved, "editCommentLine", **edit, lineStyles=[replacement])
        self.assertEqual(updated["items"][0]["comments"][0]["styles"], [rows[0], replacement, rows[2]])
        clean = perform(updated, "editCommentLine", **edit, lineStyles=[])
        self.assertEqual(clean["items"][0]["comments"][0]["styles"], [rows[0], rows[2]])
        validate_snapshot(clean)


class ProjectNoteTransferTests(unittest.TestCase):
    def test_backup_lan_authorization_and_sync_keep_both_lists_and_ranges(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        source, target = root / "source.json", root / "target.json"
        for path in (source, target):
            path.write_text(json.dumps(seed_data()), encoding="utf-8")
        repo = JsonWorkspaceRepository(source, None)
        accounts = AccountStore(root / "accounts.json")
        password = "temporary demo"
        owner = accounts.bootstrap("owner", password)
        for role in ("editor", "viewer"):
            accounts.save_account(owner, role, role, password)
        host = LanWorkspaceHost(repo, accounts, root / "identity")
        host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        editor, viewer = (RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, role, password)
                          for role in ("editor", "viewer"))
        add = {"type": "addComment", "id": "first", "body": "Done", "styles": [span(0, 0, 4, bold=True)]}
        editor.apply_action(add, 0)
        task = {**add, "noteField": "pendingTasks", "body": "Review", "styles": [span(0, 1, 3, color="#0011ff")]}
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.apply_action(task, 1)
        with self.assertRaises(RevisionConflict):
            editor.apply_action(task, 0)
        saved = editor.apply_action(task, 1)
        self.assertEqual(viewer.read(), saved)
        self.assertEqual(saved["items"][0]["pendingTasks"][0]["styles"], task["styles"])
        self.assertEqual(saved["items"][0]["comments"][0]["styles"], add["styles"])
        backup, package = root / "backup.json", root / "package.flowpilot"
        export_workspace(backup, repo.read(), {})
        self.assertEqual(read_workspace_export(backup)[0], saved)
        WorkspaceSnapshot(source).capture(package)
        peer = WorkspaceSnapshot(target)
        peer.apply(package, expected_digest=peer.capture(root / "old.flowpilot"))
        self.assertEqual(JsonWorkspaceRepository(target, None).read()["items"], saved["items"])

    def test_older_host_cannot_silently_write_pending_entries_as_plain_progress(self):
        transport = Mock()
        client = RemoteWorkspace(transport, Mock(), "session")
        add = {"type": "addComment", "id": "first", "body": "Example"}
        styles = [span(0, 0, 1, bold=True)]
        for extra in ({"noteField": "pendingTasks"}, {"styles": styles}, {"lineStyles": []},
                      {"type": "changeComments", "changes": [{"after": {"styles": styles}}]},
                      {"type": "importComments", "comments": [{"styles": styles}]}):
            with self.assertRaisesRegex(WorkspaceError, "Update FlowPilot"):
                client.apply_action({**add, **extra}, 0)
        transport.request.assert_not_called()
        transport.request.return_value = seed_data()
        client.apply_action(add, 0)
        transport.request.assert_called_once()
