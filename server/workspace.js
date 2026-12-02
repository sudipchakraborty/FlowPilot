import { randomUUID } from 'node:crypto';
import { invalid, missing } from './errors.js';

const kinds = new Set(['project', 'epic', 'task', 'subtask']);
const priorities = new Set(['low', 'medium', 'high', 'urgent']);
const editable = ['title', 'kind', 'description', 'statusId', 'priority', 'assigneeId', 'startDate', 'dueDate'];

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isNonEmptyText(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

function readRecord(value, label) {
  if (!isRecord(value)) throw invalid(`${label} must be an object.`);
  return value;
}

function readText(value, label, maxLength, { allowBlank = false } = {}) {
  if (typeof value !== 'string' || value.length > maxLength || (!allowBlank && !value.trim())) {
    throw invalid(`${label} must be ${allowBlank ? 'text' : 'non-empty text'} up to ${maxLength} characters.`);
  }
  return value.trim();
}

function isColor(value) {
  return typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value);
}

function readColor(value) {
  if (!isColor(value)) throw invalid('Color must be a hex value such as #6d55d1.');
  return value.toLowerCase();
}

function isDateOnly(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00.000Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

function isTimestamp(value) {
  return typeof value === 'string' && isDateOnly(value.slice(0, 10))
    && /^T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})$/.test(value.slice(10))
    && Number.isFinite(Date.parse(value));
}

function readDate(value, label) {
  if (value === null || isDateOnly(value)) return value;
  throw invalid(`${label} must be a valid date in YYYY-MM-DD format or null.`);
}

function getRecord(records, id, label) {
  if (typeof id !== 'string' || !id) throw invalid(`${label} ID is required.`);
  const record = records.find((entry) => entry.id === id);
  if (!record) throw missing(`${label} was not found.`);
  return record;
}

function validateItemFields(state, item) {
  item.title = readText(item.title, 'Title', 160);
  if (!kinds.has(item.kind)) throw invalid('Choose a valid work item type.');
  item.description = readText(item.description, 'Description', 12_000, { allowBlank: true });
  if (!state.statuses.some(({ id }) => id === item.statusId)) throw invalid('Choose a workspace status.');
  if (!priorities.has(item.priority)) throw invalid('Choose a valid priority.');
  if (item.assigneeId !== null && !state.members.some(({ id }) => id === item.assigneeId)) {
    throw invalid('Choose a workspace member or leave the item unassigned.');
  }
  item.startDate = readDate(item.startDate, 'Start date');
  item.dueDate = readDate(item.dueDate, 'Due date');
  if (item.startDate && item.dueDate && item.startDate > item.dueDate) {
    throw invalid('Due date must be on or after the start date.');
  }
}

function pickFields(source, keys) {
  return Object.fromEntries(keys.filter((key) => Object.hasOwn(source, key)).map((key) => [key, source[key]]));
}

function nextItemNumber(state) {
  return state.items.reduce((next, item) => {
    const number = Number(/^FP-(\d+)$/.exec(item.key)?.[1]);
    return Number.isSafeInteger(number) ? Math.max(next, number + 1) : next;
  }, state.nextItemNumber ?? 1);
}

/** Collect each descendant ID once, irrespective of item order or work type. */
function descendantIds(items, id) {
  const children = new Map();
  for (const item of items) {
    if (!children.has(item.parentId)) children.set(item.parentId, []);
    children.get(item.parentId).push(item.id);
  }
  const result = new Set([id]);
  for (const nodeId of result) {
    for (const childId of children.get(nodeId) ?? []) result.add(childId);
  }
  return result;
}

/** Find the project item itself and any enclosing projects in the current hierarchy. */
function projectAncestorIds(items, itemId) {
  const byId = new Map(items.map((item) => [item.id, item]));
  const projectIds = [];
  for (let item = byId.get(itemId); item; item = byId.get(item.parentId)) {
    if (item.kind === 'project') projectIds.push(item.id);
  }
  return projectIds;
}

function addActivity(state, context, action, itemTitle, detail, itemId = null, projectIds) {
  const entry = { id: context.createId(), itemId, itemTitle, action, detail, createdAt: context.now };
  if (itemId !== null) entry.projectIds = projectIds ?? projectAncestorIds(state.items, itemId);
  state.activity.unshift(entry);
}

function createItem(state, action, context) {
  const input = readRecord(action.item, 'Work item');
  const parentId = Object.hasOwn(input, 'parentId') ? input.parentId : null;
  if (parentId !== null) getRecord(state.items, parentId, 'Parent item');
  const number = nextItemNumber(state);
  const item = {
    id: context.createId(), key: `FP-${number}`, parentId,
    description: '', statusId: state.statuses[0].id, priority: 'medium',
    assigneeId: null, startDate: null, dueDate: null,
    ...pickFields(input, editable),
    createdAt: context.now, updatedAt: context.now, comments: [],
  };
  validateItemFields(state, item);
  state.nextItemNumber = number + 1;
  state.items.push(item);
  addActivity(state, context, 'created', item.title, `Created ${item.key}.`, item.id);
}

function updateItem(state, action, context) {
  const item = getRecord(state.items, action.id, 'Work item');
  const patch = readRecord(action.patch, 'Changes');
  if (Object.hasOwn(patch, 'parentId')) throw invalid('Use Move to change the parent of a work item.');
  const changes = pickFields(patch, editable);
  if (!Object.keys(changes).length) throw invalid('Provide at least one editable field.');
  const previousStatus = state.statuses.find(({ id }) => id === item.statusId);
  Object.assign(item, changes);
  validateItemFields(state, item);
  item.updatedAt = context.now;
  const status = state.statuses.find(({ id }) => id === item.statusId);
  const detail = previousStatus.id === status.id
    ? `Updated ${item.key}.`
    : `Changed status from ${previousStatus.name} to ${status.name}.`;
  addActivity(state, context, 'updated', item.title, detail, item.id);
}

function moveItem(state, action, context) {
  const item = getRecord(state.items, action.id, 'Work item');
  const { parentId, beforeId } = action;
  const destination = parentId === null ? null : getRecord(state.items, parentId, 'Destination item');
  if (destination && descendantIds(state.items, item.id).has(destination.id)) {
    throw invalid('Choose a destination outside this work item and its descendants.');
  }
  const before = beforeId == null ? null : getRecord(state.items, beforeId, 'Item to place before');
  if (before && (before.parentId !== parentId || before.id === item.id)) {
    throw invalid('The insertion point must be another item in the destination.');
  }

  const source = state.items.find(({ id }) => id === item.parentId);
  const sourceProjects = projectAncestorIds(state.items, item.id);
  state.items.splice(state.items.indexOf(item), 1);
  item.parentId = parentId;
  item.updatedAt = context.now;
  const lastSiblingIndex = state.items.findLastIndex((entry) => entry.parentId === parentId);
  const index = before ? state.items.indexOf(before) : lastSiblingIndex < 0 ? state.items.length : lastSiblingIndex + 1;
  state.items.splice(index, 0, item);
  const detail = source?.id === destination?.id
    ? `Reordered within ${destination?.title ?? 'the workspace root'}.`
    : `Moved from ${source?.title ?? 'the workspace root'} to ${destination?.title ?? 'the workspace root'}.`;
  const projectIds = [...new Set([...sourceProjects, ...projectAncestorIds(state.items, item.id)])];
  addActivity(state, context, 'moved', item.title, detail, item.id, projectIds);
}

function deleteItem(state, action, context) {
  const item = getRecord(state.items, action.id, 'Work item');
  const ids = descendantIds(state.items, item.id);
  const projectIds = projectAncestorIds(state.items, item.id);
  state.nextItemNumber = nextItemNumber(state);
  state.items = state.items.filter(({ id }) => !ids.has(id));
  const detail = ids.size === 1 ? `Deleted ${item.key}.` : `Deleted ${item.key} and ${ids.size - 1} nested item${ids.size === 2 ? '' : 's'}.`;
  addActivity(state, context, 'deleted', item.title, detail, item.id, projectIds);
}

function addComment(state, action, context) {
  const item = getRecord(state.items, action.id, 'Work item');
  const body = readText(action.body, 'Comment', 4_000);
  item.comments.push({ id: context.createId(), body, createdAt: context.now });
  item.updatedAt = context.now;
  addActivity(state, context, 'commented', item.title, `Commented on ${item.key}.`, item.id);
}

function updateWorkspace(state, action, context) {
  state.workspace.name = readText(action.name, 'Workspace name', 80);
  addActivity(state, context, 'workspaceUpdated', state.workspace.name, 'Updated the workspace name.');
}

function saveStatus(state, action, context) {
  const existing = action.id == null ? null : getRecord(state.statuses, action.id, 'Status');
  const name = readText(action.name, 'Status name', 40);
  const color = readColor(action.color);
  if (state.statuses.some((status) => status !== existing && status.name.toLowerCase() === name.toLowerCase())) {
    throw invalid('Choose a unique status name.');
  }
  if (existing) Object.assign(existing, { name, color });
  else state.statuses.push({ id: context.createId(), name, color });
  addActivity(state, context, existing ? 'statusUpdated' : 'statusCreated', name, existing ? 'Updated a workflow status.' : 'Added a workflow status.');
}

function saveMember(state, action, context) {
  const existing = action.id == null ? null : getRecord(state.members, action.id, 'Member');
  const name = readText(action.name, 'Member name', 80);
  const color = readColor(action.color);
  const words = name.split(/\s+/);
  const firstWord = Array.from(words[0]);
  const initials = (words.length === 1
    ? firstWord.slice(0, 2).join('')
    : firstWord[0] + Array.from(words.at(-1))[0]).toUpperCase();
  if (existing) Object.assign(existing, { name, initials, color });
  else state.members.push({ id: context.createId(), name, initials, color });
  addActivity(state, context, existing ? 'memberUpdated' : 'memberCreated', name, existing ? 'Updated a workspace member.' : 'Added a workspace member.');
}

const commands = new Map(Object.entries({ createItem, updateItem, moveItem, deleteItem, addComment, updateWorkspace, saveStatus, saveMember }));

/**
 * Validate and apply one work item or workspace command without modifying the input snapshot.
 * @param {object} current Current workspace snapshot.
 * @param {object} action Command with a type and data for that command.
 * @param {object} [services] Optional clock and ID generator.
 * @returns {object} Next workspace snapshot before the repository assigns its revision.
 */
export function applyWorkspaceAction(current, action, { now = () => new Date().toISOString(), createId = randomUUID } = {}) {
  readRecord(action, 'Action');
  const handler = commands.get(action.type);
  if (!handler) throw invalid('Choose a supported workspace action.');
  const next = structuredClone(current);
  handler(next, action, { now: now(), createId });
  return next;
}

function hasUniqueRecordIds(records) {
  const ids = new Set();
  for (const entry of records) {
    if (!isRecord(entry) || !isNonEmptyText(entry.id) || ids.has(entry.id)) return false;
    ids.add(entry.id);
  }
  return true;
}

function isSavedActivity(entry) {
  const { itemId, itemTitle, action, detail, createdAt, projectIds } = entry;
  return (itemId === null || isNonEmptyText(itemId)) && isNonEmptyText(itemTitle) && isNonEmptyText(action)
    && typeof detail === 'string' && isTimestamp(createdAt)
    && (projectIds === undefined || (Array.isArray(projectIds) && projectIds.every(isNonEmptyText)
      && new Set(projectIds).size === projectIds.length));
}

/** Check the on-disk data model and references before exposing it to callers. */
export function assertWorkspaceSnapshot(snapshot) {
  if (!isRecord(snapshot) || snapshot.version !== 1 || !Number.isSafeInteger(snapshot.revision)
    || snapshot.revision < 0 || !isRecord(snapshot.workspace) || !isNonEmptyText(snapshot.workspace.name)
    || !Array.isArray(snapshot.statuses) || !snapshot.statuses.length || !Array.isArray(snapshot.members)
    || !Array.isArray(snapshot.items) || !Array.isArray(snapshot.activity)
    || (snapshot.nextItemNumber !== undefined && (!Number.isSafeInteger(snapshot.nextItemNumber) || snapshot.nextItemNumber < 1))) {
    throw new Error('The workspace file does not match schema version 1.');
  }

  if (![snapshot.statuses, snapshot.members, snapshot.items, snapshot.activity].every(hasUniqueRecordIds)) {
    throw new Error('The workspace file contains a missing or duplicate record ID.');
  }
  if (!snapshot.statuses.every(({ name, color }) => isNonEmptyText(name) && isColor(color))
    || !snapshot.members.every(({ name, initials, color }) => isNonEmptyText(name) && typeof initials === 'string' && isColor(color))) {
    throw new Error('The workspace file contains invalid status or member settings.');
  }
  if (!snapshot.activity.every(isSavedActivity)) {
    throw new Error('The workspace file contains an invalid activity entry.');
  }

  const items = new Map(snapshot.items.map((item) => [item.id, item]));
  const statuses = new Set(snapshot.statuses.map(({ id }) => id));
  const members = new Set(snapshot.members.map(({ id }) => id));
  const keys = new Set();
  for (const item of snapshot.items) {
    if (!isNonEmptyText(item.key) || keys.has(item.key) || !isNonEmptyText(item.title)
      || typeof item.description !== 'string' || !kinds.has(item.kind) || !priorities.has(item.priority)
      || !isTimestamp(item.createdAt) || !isTimestamp(item.updatedAt)
      || (item.startDate !== null && !isDateOnly(item.startDate)) || (item.dueDate !== null && !isDateOnly(item.dueDate))
      || (item.startDate && item.dueDate && item.startDate > item.dueDate)
      || (item.parentId !== null && !items.has(item.parentId)) || !statuses.has(item.statusId)
      || (item.assigneeId !== null && !members.has(item.assigneeId))) {
      throw new Error('The workspace file contains an invalid work item or item reference.');
    }
    if (!Array.isArray(item.comments) || !hasUniqueRecordIds(item.comments)
      || !item.comments.every(({ body, createdAt }) => isNonEmptyText(body) && isTimestamp(createdAt))) {
      throw new Error(`The workspace file contains an invalid comment for ${item.key}.`);
    }
    keys.add(item.key);
  }

  const checked = new Set();
  for (const item of snapshot.items) {
    const path = new Set();
    let id = item.id;
    while (id !== null && !checked.has(id)) {
      if (path.has(id)) throw new Error('The workspace file contains an item hierarchy cycle.');
      path.add(id);
      id = items.get(id).parentId;
    }
    for (const checkedId of path) checked.add(checkedId);
  }
}
