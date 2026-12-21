"""! Atomic, item-scoped note imports through the workspace command and LAN transport."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flowpilot_desktop.collaboration import AccountStore, LanWorkspaceHost, RemoteWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError, validate_snapshot
from tests.test_core import perform, seed_data


def _note(key, **fields):
    return {"sourceId": f"github:acme/site:conversation:{key}", "noteDate": "2026-12-17",
            "body": f"Update {key}", **fields}


class CommentImportTests(unittest.TestCase):
    def test_invalid_selection_or_duplicate_never_partly_imports(self):
        original = seed_data()
        invalid = (None, {}, [], [_note(i) for i in range(1, 122)], [_note(1), None],
                   [_note(1), _note(2, body="")], [_note(1), _note(2, body="a" * 4001)],
                   [_note(1), _note(1, body="Edited on GitHub")])
        for index, batch in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(WorkspaceError):
                perform(original, "importComments", id="first", comments=batch)
        self.assertEqual(original, seed_data())

    def test_source_and_date_checked_on_write_and_reopen(self):
        for field, values in (("sourceId", [None, 4, [], "  ", "a" * 299 + "🚀"]),
                              ("noteDate", [None, "2026-02-29", "17.12.2026"])):
            for value in values:
                with self.subTest(field=field, value=value):
                    with self.assertRaises(WorkspaceError):
                        perform(seed_data(), "importComments", id="first", comments=[_note(1, **{field: value})])
                    saved = perform(seed_data(), "importComments", id="first", comments=[_note(1)])
                    saved["items"][0]["comments"][0][field] = value
                    with self.assertRaises(WorkspaceError):
                        validate_snapshot(saved)

    def test_split_leaves_source_on_original_and_allows_full_import_on_destination(self):
        note = _note(1, body="Summary\nDetails")
        saved = perform(seed_data(), "importComments", id="first", comments=[note])
        original, = saved["items"][0]["comments"]
        split = perform(saved, "moveCommentLine", id="first", commentId=original["id"], line=1, projectId="second")
        self.assertEqual(split["items"][0]["comments"], [{**original, "body": "Summary"}])
        part, = split["items"][1]["comments"]
        self.assertEqual((part["noteDate"], part["body"]), (note["noteDate"], "Details"))
        self.assertNotIn("sourceId", part)
        with self.assertRaises(WorkspaceError):
            perform(split, "importComments", id="first", comments=[note])
        copied = perform(split, "importComments", id="second", comments=[note])
        self.assertEqual(copied["items"][1]["comments"][1]["sourceId"], note["sourceId"])
        validate_snapshot(copied)
        with self.assertRaisesRegex(WorkspaceError, "already"):
            perform(copied, "moveCommentLine", id="first", commentId=original["id"], line=0, projectId="second")

    def test_lan_editor_imports_one_revision_viewer_and_duplicate_batch_cannot_write(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "workspace.json"
        path.write_text(json.dumps(seed_data()), encoding="utf-8")
        accounts = AccountStore(root / "accounts.json")
        password = "disposable password"
        owner = accounts.bootstrap("owner", password)
        for role in ("editor", "viewer"):
            accounts.save_account(owner, role, role, password)
        host = LanWorkspaceHost(JsonWorkspaceRepository(path, None), accounts, root / "identity")
        host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        editor, viewer = (RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, role, password)
                          for role in ("editor", "viewer"))
        action = {"type": "importComments", "id": "first", "comments": [_note(1), _note(2)]}
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.apply_action(action, 0)
        saved = editor.apply_action(action, 0)
        self.assertEqual(saved["revision"], 1)
        event, = saved["activity"]
        self.assertEqual(event["actor"], "editor")
        for record, note in zip(saved["items"][0]["comments"], action["comments"], strict=True):
            self.assertEqual(record, {**note, "id": record["id"], "createdAt": event["createdAt"]})
        retry = {**action, "comments": [_note(3), _note(1, body="Changed")]}
        with self.assertRaises(RevisionConflict):
            editor.apply_action(retry, 0)
        with self.assertRaisesRegex(WorkspaceError, "already"):
            editor.apply_action(retry, 1)
        self.assertEqual(viewer.read(), saved)
        self.assertEqual(JsonWorkspaceRepository(path, None).read(), saved)
