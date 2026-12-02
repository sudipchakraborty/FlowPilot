import assert from 'node:assert/strict';
import test from 'node:test';
import { getDescendantIds, getItemPath, getMoveOptions, getNextSiblingId } from './editor-model.js';

const items = [
  { id: 'launch', key: 'FP-1', title: 'Launch', kind: 'project', parentId: null },
  { id: 'website', key: 'FP-2', title: 'Website', kind: 'epic', parentId: 'launch' },
  { id: 'copy', key: 'FP-3', title: 'Copy review', kind: 'task', parentId: 'website' },
  { id: 'legal', key: 'FP-4', title: 'Legal approval', kind: 'subtask', parentId: 'copy' },
  { id: 'handoff', key: 'FP-5', title: 'Handoff', kind: 'task', parentId: 'launch' },
  { id: 'research', key: 'FP-6', title: 'Research', kind: 'project', parentId: null },
];

test('move choices exclude the item and all descendants while keeping other kinds available', () => {
  assert.deepEqual([...getDescendantIds(items, 'website')], ['copy', 'legal']);
  assert.deepEqual(getMoveOptions(items, 'website').map(({ id }) => id), ['launch', 'handoff', 'research']);
  assert.equal(getMoveOptions(items, 'website')[1].path, 'Launch / Handoff');
});

test('breadcrumbs and insertion positions follow the source hierarchy', () => {
  assert.deepEqual(getItemPath(items, 'legal').map(({ id }) => id), ['launch', 'website', 'copy', 'legal']);
  assert.equal(getNextSiblingId(items, items[1]), 'handoff');
  assert.equal(getNextSiblingId(items, items[4]), '');
  assert.equal(getNextSiblingId(items, items[0]), 'research');
});
