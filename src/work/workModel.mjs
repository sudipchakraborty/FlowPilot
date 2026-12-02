const millisecondsPerDay = 86_400_000;

/**
 * @brief Lists the ancestors of an item from its immediate parent to the root.
 * @param {string|null} parentId Start at this parent.
 * @param {Map<string, object>} byId Workspace items keyed by identity.
 * @returns {object[]} Ancestors in nearest-first order.
 */
export function ancestors(parentId, byId) {
  const seen = new Set();
  const result = [];
  let parent = byId.get(parentId);
  while (parent && !seen.has(parent.id)) {
    seen.add(parent.id);
    result.push(parent);
    parent = byId.get(parent.parentId);
  }
  return result;
}

/**
 * @brief Lays out visible items in preorder using their nearest visible ancestor.
 * @param {object[]} items Items in their displayed sibling order.
 * @param {object[]} allItems Complete workspace items including filtered ancestors.
 * @param {boolean} showHierarchy Whether to organize visible descendants into a tree.
 * @returns {object[]} Rows with their display depth, status group and parent metadata.
 */
export function planRows(items, allItems, showHierarchy) {
  const visible = new Set(items.map(({ id }) => id));
  const byId = new Map(allItems.map((item) => [item.id, item]));
  const childRows = new Map();

  for (const item of items) {
    const lineage = ancestors(item.parentId, byId);
    const parent = showHierarchy && lineage.find(({ id }) => visible.has(id));
    const visibleParentId = parent?.id ?? null;
    const siblings = childRows.get(visibleParentId) ?? [];
    siblings.push({ item, visibleParentId, actualParentId: item.parentId ?? null, lineage });
    childRows.set(visibleParentId, siblings);
  }

  const pending = (childRows.get(null) ?? []).map((row) => ({
    ...row, groupStatusId: row.item.statusId, depth: 0,
  })).reverse();
  const result = [];

  while (pending.length) {
    const row = pending.pop();
    const children = childRows.get(row.item.id) ?? [];
    result.push({ ...row, hasChildren: children.length > 0 });
    for (let index = children.length - 1; index >= 0; index--) {
      pending.push({ ...children[index], groupStatusId: row.groupStatusId, depth: row.depth + 1 });
    }
  }
  return result;
}

/** @brief Formats a date-only value in UTC to preserve the chosen calendar day. */
export function dateLabel(value, options = { month: 'short', day: 'numeric' }) {
  const date = typeof value === 'number'
    ? new Date(value * millisecondsPerDay)
    : new Date(`${value}T00:00:00Z`);
  return new Intl.DateTimeFormat(undefined, { ...options, timeZone: 'UTC' }).format(date);
}

function dayNumber(value) {
  return value ? Date.parse(`${value}T00:00:00Z`) / millisecondsPerDay : NaN;
}

/**
 * @brief Builds a bounded number of calendar markers and inclusive item spans.
 * @param {object[]} items Workspace items with optional ISO start and due dates.
 * @returns {object} Timeline origin, day count, markers, scheduled and unscheduled items.
 */
export function timelineScale(items) {
  const scheduled = [];
  const unscheduled = [];
  let firstDay = Infinity;
  let lastDay = -Infinity;

  for (const item of items) {
    const startDay = dayNumber(item.startDate);
    const dueDay = dayNumber(item.dueDate);
    if (!Number.isFinite(startDay) && !Number.isFinite(dueDay)) {
      unscheduled.push(item);
      continue;
    }
    const start = Number.isFinite(startDay) ? startDay : dueDay;
    const end = Number.isFinite(dueDay) ? Math.max(start, dueDay) : start;
    scheduled.push({ item, start, end });
    firstDay = Math.min(firstDay, start);
    lastDay = Math.max(lastDay, end);
  }

  if (!scheduled.length) return { scheduled, unscheduled, origin: 0, dayCount: 0, markers: [] };

  const range = lastDay - firstDay + 1;
  const step = Math.max(1, Math.ceil(range / 7));
  const origin = firstDay - Math.floor(step / 2);
  const dayCount = Math.max(7, lastDay - origin + step);
  const markers = [];
  for (let offset = 0; offset < dayCount; offset += step) markers.push(offset);

  scheduled.sort((left, right) => left.start - right.start);
  return { scheduled, unscheduled, origin, dayCount, markers };
}
