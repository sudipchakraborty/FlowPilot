/** @file Tree and field helpers shared by FlowPilot's item editing surfaces. */

export const itemKinds = {
  project: 'Project',
  epic: 'Epic',
  task: 'Task',
  subtask: 'Subtask',
};

export const itemPriorities = {
  low: 'Low',
  medium: 'Medium',
  high: 'High',
  urgent: 'Urgent',
};

/** @returns {Map<string, object>} Lookup indexed by stable item ID. */
export function indexItems(items) {
  return new Map(items.map((item) => [item.id, item]));
}

/** @returns {object[]} The root-to-item path, including the item. */
export function getItemPath(items, id) {
  const indexed = items instanceof Map ? items : indexItems(items);
  const visited = new Set();
  const path = [];

  while (indexed.has(id) && !visited.has(id)) {
    const item = indexed.get(id);
    visited.add(id);
    path.push(item);
    id = item.parentId;
  }

  return path.reverse();
}

/** @returns {Set<string>} IDs in the item's subtree, excluding the item itself. */
export function getDescendantIds(items, id) {
  const childIds = new Map();
  for (const item of items) {
    const children = childIds.get(item.parentId) ?? [];
    children.push(item.id);
    childIds.set(item.parentId, children);
  }

  const visited = new Set([id]);
  const remaining = [id];
  for (const currentId of remaining) {
    for (const childId of childIds.get(currentId) ?? []) {
      if (visited.has(childId)) continue;
      visited.add(childId);
      remaining.push(childId);
    }
  }

  visited.delete(id);
  return visited;
}

/** @returns {object[]} Available parent items with human-readable paths. */
export function getMoveOptions(items, itemId) {
  const indexed = indexItems(items);
  const excluded = itemId == null ? new Set() : getDescendantIds(items, itemId);
  excluded.add(itemId);

  return items.filter(({ id }) => !excluded.has(id)).map((item) => ({
    ...item,
    path: getItemPath(indexed, item.id).map(({ title }) => title).join(' / '),
  }));
}

/** @returns {string} Next sibling ID or an empty string for the last position. */
export function getNextSiblingId(items, item) {
  const siblings = items.filter(({ parentId }) => parentId === item.parentId);
  const index = siblings.findIndex(({ id }) => id === item.id);
  return index < 0 ? '' : siblings[index + 1]?.id ?? '';
}

/** @returns {string} A local display label for a persisted comment timestamp. */
export function formatCommentDate(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}
