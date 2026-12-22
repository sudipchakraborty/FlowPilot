"""Pull-only startup checks against local, disposable Git repositories."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flowpilot_desktop.source_updates import UpdateBlocked, pull_updates
from tests.test_source_git import commit, git, write


@unittest.skipUnless(shutil.which("git"), "Requires local Git")
class PullUpdatesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Build a pristine fixture once to avoid repeated Git setup on Windows.
        root = Path(cls.enterClassContext(TemporaryDirectory(prefix="FlowPilot base "))).resolve()
        cls.template = root / "origin"
        git(root, "init", "--initial-branch=main", str(cls.template))
        git(cls.template, "config", "user.name", "Test")
        git(cls.template, "config", "user.email", "test@example.invalid")
        # The remote accepts pushes, so a regression that publishes would be observable.
        git(cls.template, "config", "receive.denyCurrentBranch", "updateInstead")
        write(cls.template, ".gitignore", "data/desktop-workspace.json\nsrc/ignored.js\n")
        write(cls.template, "desktop/requirements.txt", "example==1.0\n")
        git(cls.template, "add", ".")
        commit(cls.template, "README.md", "Original")
        cls.initial = git(cls.template, "rev-parse", "HEAD")

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="FlowPilot updates "))).resolve()
        self.origin, self.local = root / "origin", root / "office"
        shutil.copytree(self.template, self.origin)
        git(root, "clone", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            self.origin.as_uri(), str(self.local))

    def pull(self):
        return pull_updates(self.local, remote_url=self.origin.as_uri())

    def assert_blocked(self, expected=None):
        with self.assertRaises(UpdateBlocked):
            self.pull()
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), expected or self.initial)

    def test_forward_once_preserving_the_workspace(self):
        git(self.local, "config", "branch.main.mergeOptions", "--squash")
        write(self.local, "data/desktop-workspace.json", "{}")
        name = "desktop/flowpilot_desktop/new.py"
        write(self.origin, "progress.md", "Milestone 2\n")
        write(self.origin, "src/app.js", "let newVersion = true;")
        git(self.origin, "add", "progress.md", "src/app.js")
        commit(self.origin, name, "value = 2")
        self.assertIs(self.pull(), True)
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), git(self.origin, "rev-parse", "HEAD"))
        self.assertEqual((self.local / name).read_text(), "value = 2")
        self.assertEqual((self.local / "progress.md").read_text(), "Milestone 2\n")
        self.assertIs(self.pull(), False)
        self.assertEqual((self.local / "data/desktop-workspace.json").read_text(), "{}")

    def test_local_edits_cannot_trigger_a_commit_or_push(self):
        write(self.local, "README.md", "Unpublished edit")
        self.assert_blocked()
        self.assertEqual(git(self.origin, "rev-parse", "HEAD"), self.initial)
        self.assertEqual((self.local / "README.md").read_text(), "Unpublished edit")
        self.assertEqual(git(self.local, "show", ":README.md"), "Original")

    def test_even_unrelated_untracked_and_staged_edits_prevent_updating(self):
        commit(self.origin, "README.md", "Published")
        write(self.local, "src/entry.js", "unpublished")
        self.assert_blocked()
        self.assertEqual(git(self.local, "status", "--porcelain", "-uall"), "?? src/entry.js")
        git(self.local, "add", "src/entry.js")
        self.assert_blocked()
        self.assertEqual(git(self.local, "show", ":src/entry.js"), "unpublished")

    def test_ahead_and_diverged_history_stays_local(self):
        commit(self.local, "src/entry.js", "local")
        tip = git(self.local, "rev-parse", "HEAD")
        self.assert_blocked(tip)
        self.assertEqual(git(self.origin, "rev-parse", "HEAD"), self.initial)
        commit(self.origin, "README.md", "Published")
        published = git(self.origin, "rev-parse", "HEAD")
        self.assert_blocked(tip)
        self.assertEqual(git(self.origin, "rev-parse", "HEAD"), published)

    def test_wrong_branch_or_git_operation_cannot_apply_an_available_update(self):
        commit(self.origin, "README.md", "Published")
        git(self.local, "switch", "-c", "other", "--track", "origin/main")
        self.assert_blocked()
        git(self.local, "switch", "main")
        write(self.local, ".git/MERGE_HEAD", self.initial + "\n")
        self.assert_blocked()
        self.assertTrue((self.local / ".git/MERGE_HEAD").exists())

    def test_unexpected_remote_is_rejected_before_fetch(self):
        commit(self.origin, "README.md", "Published")
        # A different URL spelling reaches the same repository if validation is skipped.
        git(self.local, "remote", "set-url", "origin", self.origin.as_uri() + "/")
        self.assert_blocked()
        self.assertEqual(git(self.local, "rev-parse", "origin/main"), self.initial)

    def test_edit_during_update_stops_the_fast_forward(self):
        commit(self.origin, "README.md", "Published")

        def edit_at_last_step(message):
            if "applying" in message.lower():
                write(self.local, "src/entry.js", "unsaved")

        with self.assertRaises(UpdateBlocked):
            pull_updates(self.local, remote_url=self.origin.as_uri(), notify=edit_at_last_step)
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), self.initial)
        self.assertEqual((self.local / "src/entry.js").read_text(), "unsaved")

    def test_skip_worktree_cannot_leave_an_old_module_after_a_fast_forward(self):
        git(self.local, "update-index", "--skip-worktree", "README.md")
        commit(self.origin, "README.md", "Published")
        self.assert_blocked()

    def test_unavailable_remote_keeps_local_version(self):
        self.origin.rename(self.origin.with_name("disconnected"))
        self.assert_blocked()
        self.assertEqual((self.local / "README.md").read_text(), "Original")

    def reject_incoming(self, name, value):
        write(self.origin, name, value)
        git(self.origin, "add", "-f", "--", name)
        git(self.origin, "commit", "-m", "Candidate")
        self.assert_blocked()
        self.assertEqual(git(self.local, "status", "--porcelain"), "")

    def test_ignored_collision_cannot_overwrite_existing_file(self):
        write(self.local, "src/ignored.js", "local")
        self.reject_incoming("src/ignored.js", "incoming")
        self.assertEqual((self.local / "src/ignored.js").read_text(), "local")

    def test_incoming_executable_is_never_checked_out(self):
        # Reuse an inert text blob without creating an EXE on disk, even in the fixture.
        name = "desktop/flowpilot_desktop/helper.exe"
        blob = git(self.origin, "rev-parse", "HEAD:README.md")
        git(self.origin, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
        git(self.origin, "commit", "-m", "Candidate")
        self.assert_blocked()
        self.assertFalse((self.local / name).exists())

    def test_workspace_is_protected_even_before_first_launch(self):
        self.reject_incoming("data/desktop-workspace.json", "{}")
        self.assertFalse((self.local / "data/desktop-workspace.json").exists())

    def test_incomplete_python_stays_out_of_the_checkout(self):
        self.reject_incoming("desktop/flowpilot_desktop/new.py", "def incomplete(")

    def test_dependency_changes_require_manual_review(self):
        self.reject_incoming("desktop/requirements.txt", "example==2.0")
        self.assertEqual((self.local / "desktop/requirements.txt").read_text(), "example==1.0\n")
