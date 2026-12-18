"""Regression tests for destination eligibility and sibling placement."""

import unittest

from ..selectors import descendants
from .model import item_path, next_sibling_id


class ItemHierarchyTests(unittest.TestCase):
    def setUp(self):
        self.items = [
            {'id': 'a', 'title': 'Launch', 'parentId': None},
            {'id': 'b', 'title': 'Website', 'parentId': 'a'},
            {'id': 'c', 'title': 'Copy review', 'parentId': 'b'},
            {'id': 'd', 'title': 'Legal approval', 'parentId': 'c'},
            {'id': 'e', 'title': 'Release', 'parentId': 'a'},
            {'id': 'f', 'title': 'Research', 'parentId': None},
        ]

    def test_descendants_and_paths_keep_nested_items_distinct(self):
        self.assertEqual(descendants(self.items, 'b'), {'c', 'd'})
        self.assertEqual(item_path(self.items, 'd'), 'Launch / Website / Copy review / Legal approval')

    def test_next_position_follows_sibling_order(self):
        self.assertEqual(next_sibling_id(self.items, self.items[1]), 'e')
        self.assertIsNone(next_sibling_id(self.items, self.items[4]))


if __name__ == '__main__':
    unittest.main()
