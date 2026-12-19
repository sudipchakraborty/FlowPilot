"""Source publishing must never collect workspaces, builds, or local secrets."""

import unittest

from flowpilot_desktop.source_policy import allowed_path, validate_content


class SourcePolicyTests(unittest.TestCase):
    def test_only_sources_in_the_application_and_tests_are_eligible(self):
        for name in ('desktop/flowpilot_desktop/editor/dialog.py', 'src/editor/Item.jsx',
                     'desktop/windows/start.py', 'server/index.js', 'tests/create.test.mjs',
                     'desktop/tests/test_work.py', 'src/work/work.css'):
            with self.subTest(name=name):
                self.assertTrue(allowed_path(name, new=True))
        self.assertTrue(allowed_path('README.md', new=False))
        self.assertFalse(allowed_path('README.md', new=True))

    def test_local_data_and_generated_or_hidden_files_are_never_sources(self):
        for name in ('.env', '.env.backup', 'desktop/.env', 'data/workspace.json', 'data/seed.json', 'desktop/.venv/Lib/library.py',
                     'desktop/flowpilot_desktop/.env', 'src/.hidden/test.js', 'src/deploy.key',
                     'src/customer.json', 'src/profile.local.js', 'src/node_modules/package/file.js',
                     'src/../outside.js', 'src/dist/app.js', 'src/api.private.js', 'src/keys.py',
                     'src/private/client.js', 'desktop/tests/secrets/sample.py',
                     'docs/confidential.md', 'tests/private-key.pem', 'backup.flowpilot'):
            with self.subTest(name=name):
                self.assertFalse(allowed_path(name, new=True))
                self.assertFalse(allowed_path(name, new=False))

    def test_private_material_and_broken_edits_pause_publication_without_echoing_the_data(self):
        marker = 'gh' + 'p_' + 'X' * 36
        for data in (marker, '-----BEGIN ' + 'PRIVATE KEY-----', 'x = 1\x00',
                     'https://user:' + 'password@example.org/team', 'def unfinished('):
            with self.subTest(data=data[:4]), self.assertRaises(ValueError) as raised:
                validate_content('desktop/flowpilot_desktop/app.py', data.encode())
            self.assertNotIn(marker, str(raised.exception))
        validate_content('desktop/flowpilot_desktop/app.py', b'print("OK")')
