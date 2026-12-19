"""Source handoff between two local checkouts, without contacting GitHub."""

import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flowpilot_desktop.source_git import SourceGit, SourceSyncError


def git(folder, *args):
    return subprocess.run(["git", *args], cwd=folder, capture_output=True, check=True).stdout.decode().strip()


def write(folder, name, text):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(folder, name, text):
    write(folder, name, text)
    git(folder, "add", "--", name)
    git(folder, "commit", "-m", "Local edit")


@unittest.skipUnless(shutil.which("git"), "Requires local Git")
class SourceGitTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="FlowPilot source "))).resolve()
        self.origin, self.home, self.office = root / "origin.git", root / "home", root / "office"
        git(root, "init", "--bare", "--initial-branch=main", str(self.origin))
        for path in (self.home, self.office):
            git(root, "clone", self.origin.as_uri(), str(path))
            git(path, "config", "user.name", "Test")
            git(path, "config", "user.email", "test@example.invalid")
            if path == self.home:
                write(path, "src/app.js", "let value = 1;")
                write(path, "src/unused.js", "let unused = 1;")
                write(path, "data/seed.json", "{}")
                write(path, ".gitignore", "src/ignored.js\n")
                git(path, "add", "--", "src/app.js", "src/unused.js", "data/seed.json", ".gitignore")
                git(path, "commit", "-m", "Initial")
                git(path, "push", "-u", "origin", "main")
        self.a = SourceGit(self.home, remote_url=self.origin.as_uri())
        self.b = SourceGit(self.office, remote_url=self.origin.as_uri())
        self.initial = git(self.origin, "rev-parse", "main")

    def test_edit_create_delete_and_pull_without_publishing_unrelated_files(self):
        name = "desktop/flowpilot_desktop/new_item.py"
        write(self.home, name, "print('new')")
        write(self.home, "src/app.js", "let value = 2;")
        (self.home / "src/unused.js").unlink()
        write(self.home, "data/private.json", "{}")
        self.assertCountEqual(self.a.changes(), [name, "src/app.js", "src/unused.js"])
        messages = []
        self.a.sync(notify=messages.append)
        self.assertTrue(any("push" in text.lower() for text in messages))
        self.assertEqual(self.a.head(), git(self.origin, "rev-parse", "main"))
        self.assertEqual(git(self.home, "status", "--porcelain", "-uall"), "?? data/private.json")
        with self.assertRaisesRegex(SourceSyncError, "behind"):
            self.b.sync()
        self.assertEqual(self.b.head(), self.initial)
        self.b.sync(pull=True)
        self.assertEqual(self.b.head(), self.a.head())
        self.assertEqual((self.office / name).read_text(), "print('new')")
        self.assertFalse((self.office / "data/private.json").exists())
        self.assertFalse((self.office / "src/unused.js").exists())
        self.assertFalse(self.b.changes())

    def test_push_unpublished_commit_and_stop_on_dirty_or_divergent_checkout(self):
        commit(self.home, "src/app.js", "let value = 2;")
        self.a.sync()
        self.assertEqual(git(self.origin, "rev-parse", "main"), self.a.head())
        write(self.office, "src/office.js", "let local = true;")
        with self.assertRaises(SourceSyncError):
            self.b.sync(pull=True)
        self.assertEqual(self.b.head(), self.initial)
        commit(self.office, "src/office.js", "let local = true;")
        local = self.b.head()
        with self.assertRaisesRegex(SourceSyncError, "diverg"):
            self.b.sync(pull=True)
        self.assertEqual(self.b.head(), local)
        self.assertEqual(git(self.origin, "rev-parse", "main"), self.a.head())

    def test_unapproved_path_or_secret_in_intermediate_commit_blocks_entire_push(self):
        token = "gh" + "p_" + "Z" * 36
        for folder, client, name, text in (
            (self.home, self.a, "data/seed.json", '{"private":true}'),
            (self.office, self.b, "src/app.js", token),
        ):
            commit(folder, name, text)
            commit(folder, name, "{}")
            with self.assertRaises(SourceSyncError) as caught:
                client.sync()
            self.assertNotIn(token, str(caught.exception))
            self.assertEqual(git(self.origin, "rev-parse", "main"), self.initial)

    def test_never_stage_bad_content_or_use_the_users_index(self):
        write(self.home, "src/app.js", "let value = 2;")
        write(self.home, "desktop/flowpilot_desktop/broken.py", "def incomplete(")
        with self.assertRaises(SourceSyncError):
            self.a.sync()
        self.assertFalse(git(self.home, "diff", "--cached", "--name-only"))
        write(self.office, "src/app.js", "let value = 3;")
        git(self.office, "add", "--", "src/app.js")
        write(self.office, "src/app.js", "let value = 4;")
        with self.assertRaisesRegex(SourceSyncError, "staged"):
            self.b.sync()
        self.assertEqual(git(self.office, "show", ":src/app.js"), "let value = 3;")
        self.assertEqual(self.b.head(), self.initial)

    def test_changes_during_comparison_do_not_get_committed_or_merged(self):
        write(self.home, "src/app.js", "let value = 2;")

        def stage_while_syncing(message):
            if "committing" in message.lower():
                git(self.home, "add", "--", "src/app.js")

        with self.assertRaises(SourceSyncError):
            self.a.sync(notify=stage_while_syncing)
        self.assertEqual(self.a.head(), self.initial)
        self.assertEqual(git(self.home, "show", ":src/app.js"), "let value = 2;")
        git(self.home, "commit", "-m", "Manual edit")
        git(self.home, "push", "origin", "main")

        def edit_while_syncing(message):
            if "pulling" in message.lower():
                write(self.office, "src/unused.js", "let editing = true;")

        with self.assertRaises(SourceSyncError):
            self.b.sync(pull=True, notify=edit_while_syncing)
        self.assertEqual(self.b.head(), self.initial)

    def test_new_remote_commit_during_push_is_never_replaced(self):
        write(self.home, "src/app.js", "let value = 2;")

        def another_writer(message):
            if "pushing" in message.lower():
                commit(self.office, "src/office.js", "let editing = true;")
                git(self.office, "push", "origin", "main")

        with self.assertRaisesRegex(SourceSyncError, "Push failed"):
            self.a.sync(notify=another_writer)
        self.assertNotEqual(self.a.head(), self.initial)
        self.assertEqual(git(self.origin, "rev-parse", "main"), self.b.head())

    def test_disabling_sync_during_fetch_or_history_check_prevents_publication(self):
        active = True
        client = SourceGit(self.home, remote_url=self.origin.as_uri(), active=lambda: active)
        write(self.home, "src/app.js", "let value = 2;")
        for stage in ("committing", "pushing"):
            active = True

            def disable(message):
                nonlocal active
                if stage in message.lower():
                    active = False

            with self.assertRaisesRegex(SourceSyncError, "disabled"):
                client.sync(notify=disable)
            self.assertEqual(git(self.origin, "rev-parse", "main"), self.initial)
            if stage == "committing":
                self.assertEqual(self.a.head(), self.initial)

    def test_possible_credentials_in_manual_commit_messages_block_upload(self):
        private = "gh" + "p_" + "Z" * 36
        git(self.home, "commit", "--allow-empty", "-m", "Temporary " + private)
        with self.assertRaisesRegex(SourceSyncError, "credential") as caught:
            self.a.sync()
        self.assertNotIn(private, str(caught.exception))
        self.assertEqual(git(self.origin, "rev-parse", "main"), self.initial)

    def test_tracked_private_changes_and_bulk_removals_require_manual_review(self):
        write(self.home, "data/seed.json", '{"personal":true}')
        with self.assertRaises(SourceSyncError):
            self.a.sync()
        for number in range(6):
            write(self.office, f"src/entry{number}.js", "let value = 2;")
        self.b.sync()
        published = self.b.head()
        for number in range(6):
            (self.office / f"src/entry{number}.js").unlink()
        with self.assertRaisesRegex(SourceSyncError, "deletion"):
            self.b.sync()
        self.assertEqual(self.b.head(), published)

    def test_reject_foreign_destinations_and_unexpected_branch_or_operation(self):
        write(self.home, "src/app.js", "let value = 2;")
        git(self.home, "remote", "set-url", "--push", "origin", self.office.as_uri())
        with self.assertRaisesRegex(SourceSyncError, "origin"):
            self.a.sync()
        git(self.home, "remote", "set-url", "origin", self.office.as_uri())
        git(self.home, "remote", "set-url", "--push", "origin", self.origin.as_uri())
        with self.assertRaisesRegex(SourceSyncError, "origin"):
            self.a.sync()
        git(self.office, "switch", "-c", "feature")
        with self.assertRaisesRegex(SourceSyncError, "feature"):
            self.b.sync()
        git(self.office, "switch", "main")
        git(self.office, "branch", "--unset-upstream")
        with self.assertRaisesRegex(SourceSyncError, "origin/main"):
            self.b.sync()
        git(self.office, "branch", "--set-upstream-to=origin/main")
        write(self.office, ".git/MERGE_HEAD", self.initial + "\n")
        with self.assertRaises(SourceSyncError):
            self.b.sync()
        self.assertEqual(self.a.head(), self.initial)
        self.assertEqual(git(self.origin, "rev-parse", "main"), self.initial)

    def test_clean_fast_forward_cannot_overwrite_ignored_work(self):
        write(self.home, "src/ignored.js", "from home")
        git(self.home, "add", "-f", "--", "src/ignored.js")
        git(self.home, "commit", "-m", "Track a previously ignored path")
        git(self.home, "push", "origin", "main")
        write(self.office, "src/ignored.js", "from office")
        with self.assertRaises(SourceSyncError):
            self.b.sync(pull=True)
        self.assertEqual((self.office / "src/ignored.js").read_text(), "from office")
        self.assertEqual(self.b.head(), self.initial)
