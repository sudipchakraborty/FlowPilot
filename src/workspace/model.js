/** @file Workspace selectors shared by navigation, search, and filtering. */

export const emptyFilters = Object.freeze({ statusId: '', assigneeId: '', priority: '', dueSoon: false });
export const priorities = ['low', 'medium', 'high', 'urgent'];

/** @returns {Set<string>} All item IDs below the selected parent. */
export function descendantIds(items, parentId) {
  const byParent = new Map();
  for (const item of items) {
    if (!byParent.has(item.parentId)) byParent.set(item.parentId, []);
    byParent.get(item.parentId).push(item.id);
  }
  const result = new Set();
  const pending = [...(byParent.get(parentId) ?? [])];
  while (pending.length) {
    const id = pending.pop();
    if (result.has(id)) continue;
    result.add(id);
    pending.push(...(byParent.get(id) ?? []));
  }
  return result;
}

/** @returns {string} Ancestor names from the workspace root to the item's parent. */
export function parentPath(item, itemsById) {
  const names = [];
  const visited = new Set([item.id]);
  let parent = itemsById.get(item.parentId);
  while (parent && !visited.has(parent.id)) {
    visited.add(parent.id);
    names.push(parent.title);
    parent = itemsById.get(parent.parentId);
  }
  return names.reverse().join(' / ');
}

function localDateKey(date) {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}

/** @returns {(item: object) => boolean} Predicate for open items due over the next seven calendar days. */
export function dueSoonPredicate(today = new Date()) {
  const end = new Date(today);
  end.setDate(end.getDate() + 6);
  const startKey = localDateKey(today);
  const endKey = localDateKey(end);
  return (item) => Boolean(item.dueDate && item.statusId !== 'done' && item.dueDate >= startKey && item.dueDate <= endKey);
}

/** @returns {object[]} Items matching every active filter, in incoming order. */
export function filterItems(items, filters, dueSoon) {
  return items.filter((item) => (
    (!filters.statusId || item.statusId === filters.statusId)
    && (!filters.assigneeId || (item.assigneeId ?? 'unassigned') === filters.assigneeId)
    && (!filters.priority || item.priority === filters.priority)
    && (!filters.dueSoon || dueSoon(item))
  ));
}

/** @returns {object[]} Items that contain all search terms in their title, key, type, or description. */
export function searchItems(items, query) {
  const words = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return items.filter((item) => {
    const searchable = `${item.title} ${item.key} ${item.kind} ${item.description}`.toLocaleLowerCase();
    return words.every((word) => searchable.includes(word));
  });
}
