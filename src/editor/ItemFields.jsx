import { Boxes, ClipboardList, Folder, GitBranch } from 'lucide-react';
import { itemKinds, itemPriorities } from './editor-model.js';

const kindIcons = { project: Folder, epic: Boxes, task: ClipboardList, subtask: GitBranch };

/** @param {object} props Item kind and optional icon size. */
export function KindIcon({ kind, size = 16 }) {
  const Icon = kindIcons[kind] ?? ClipboardList;
  return <Icon aria-hidden="true" className={`editor-kind-icon editor-kind-${kind}`} size={size} />;
}

/** Renders the common create and update fields for a work item. */
export function ItemFields({ value, statuses, members, onChange, focusTitle = false, disabled = false }) {
  return (
    <fieldset className="editor-fields" disabled={disabled}>
      <legend className="editor-sr-only">Item properties</legend>
      <label className="editor-field editor-field-wide">
        <span>Title <span className="editor-required" aria-hidden="true">*</span></span>
        <input required maxLength={160} data-editor-focus={focusTitle ? '' : undefined} placeholder="What needs to be done?" value={value.title} onChange={(event) => onChange('title', event.target.value)} />
      </label>
      <label className="editor-field">
        <span>Type</span>
        <select value={value.kind} onChange={(event) => onChange('kind', event.target.value)}>
          {Object.entries(itemKinds).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label className="editor-field">
        <span>Status</span>
        <select required value={value.statusId} onChange={(event) => onChange('statusId', event.target.value)}>
          {statuses.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
      <label className="editor-field">
        <span>Assignee</span>
        <select value={value.assigneeId ?? ''} onChange={(event) => onChange('assigneeId', event.target.value || null)}>
          <option value="">Unassigned</option>
          {members.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
      <label className="editor-field">
        <span>Priority</span>
        <select value={value.priority} onChange={(event) => onChange('priority', event.target.value)}>
          {Object.entries(itemPriorities).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label className="editor-field">
        <span>Start date</span>
        <input type="date" value={value.startDate ?? ''} onChange={(event) => onChange('startDate', event.target.value || null)} />
      </label>
      <label className="editor-field">
        <span>Due date</span>
        <input type="date" min={value.startDate ?? undefined} value={value.dueDate ?? ''} onChange={(event) => onChange('dueDate', event.target.value || null)} />
      </label>
      <label className="editor-field editor-field-wide">
        <span>Description</span>
        <textarea rows={3} maxLength={12000} placeholder="Add details, decisions, or acceptance criteria" value={value.description} onChange={(event) => onChange('description', event.target.value)} />
      </label>
    </fieldset>
  );
}
