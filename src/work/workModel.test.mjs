import assert from 'node:assert/strict';
import { test } from 'node:test';
import { planRows, timelineScale } from './workModel.mjs';

test('a filtered list places a match under the closest visible ancestor', () => {
  const items = [
    { id: 'task', parentId: 'epic', statusId: 'review' },
    { id: 'project', parentId: null, statusId: 'todo' },
    { id: 'epic', parentId: 'project', statusId: 'doing' },
    { id: 'sibling', parentId: 'project', statusId: 'doing' },
  ];
  const rows = planRows([items[0], items[1], items[3]], items, true);
  assert.deepEqual(rows.map(({ item, groupStatusId, depth, visibleParentId }) =>
    [item.id, groupStatusId, depth, visibleParentId]), [
    ['project', 'todo', 0, null],
    ['task', 'todo', 1, 'project'],
    ['sibling', 'todo', 1, 'project'],
  ]);
  assert.equal(rows[1].actualParentId, 'epic');
});

test('a flat cross-project result preserves each item status and display order', () => {
  const items = [
    { id: 'parent', parentId: null, statusId: 'review' },
    { id: 'child', parentId: 'parent', statusId: 'doing' },
  ];
  const rows = planRows([...items].reverse(), items, false);
  assert.deepEqual(rows.map(({ item, groupStatusId, depth }) =>
    [item.id, groupStatusId, depth]), [['child', 'doing', 0], ['parent', 'review', 0]]);
});

test('timeline renders one-ended dates as one day and keeps undated work separate', () => {
  const scale = timelineScale([
    { id: 'first', startDate: '2026-03-08', dueDate: '2026-03-10' },
    { id: 'last', dueDate: '2026-03-26' },
    { id: 'unscheduled' },
  ]);
  const [first, last] = scale.scheduled;
  assert.equal(first.end - first.start, 2);
  assert.equal(last.end, last.start);
  assert.equal(last.start - first.start, 18);
  assert.deepEqual(scale.unscheduled.map(({ id }) => id), ['unscheduled']);
  assert.ok(scale.dayCount >= 19);
});
