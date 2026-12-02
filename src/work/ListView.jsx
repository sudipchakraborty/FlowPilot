import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, GripVertical, Move, Plus } from 'lucide-react';
import { ancestors, planRows } from './workModel.mjs';
import { AssigneeBadge, PriorityBadge, StatusControl, TypeIcon, ViewEmpty, WorkDate } from './WorkItemParts.jsx';

const dropType = 'application/x-flowpilot-item';

function Toggle({ expanded, label, onClick }) {
  const Icon = expanded ? ChevronDown : ChevronRight;
  return <button type="button" className="work-toggle" aria-expanded={expanded} aria-label={label} onClick={onClick}>
    <Icon size={15} aria-hidden="true" />
  </button>;
}

function visibleRows(rows, closed) {
  const hidden = new Set();
  return rows.filter(({ item, visibleParentId }) => {
    if (!hidden.has(visibleParentId) && !closed.has(visibleParentId)) return true;
    hidden.add(item.id);
    return false;
  });
}

/**
 * @brief The grouped work table. Explicit drop targets distinguish reordering from nesting.
 * @param {object} props View data and callbacks provided by the workspace.
 */
export default function ListView({
  items, allItems, statuses, membersById, showHierarchy, onOpen, onCreate, onStatus, onMove, selectedId,
}) {
  const [closedGroups, setClosedGroups] = useState(() => new Set());
  const [closedParents, setClosedParents] = useState(() => new Set());
  const [dragId, setDragId] = useState(null);
  const [target, setTarget] = useState(null);
  const rows = useMemo(() => planRows(items, allItems, showHierarchy), [items, allItems, showHierarchy]);
  const byId = useMemo(() => new Map(allItems.map((item) => [item.id, item])), [allItems]);
  const statusById = new Map(statuses.map((status) => [status.id, status]));
  const groups = new Map(statuses.map(({ id }) => [id, []]));
  for (const row of rows) groups.get(row.groupStatusId)?.push(row);

  function toggle(setClosed, id) {
    setClosed((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function startDrag(event, id) {
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData(dropType, id);
    setDragId(id);
  }

  function clearDrag() {
    setDragId(null);
    setTarget(null);
  }

  function validTarget(parentId, beforeId) {
    return dragId && beforeId !== dragId && parentId !== dragId &&
      !ancestors(parentId, byId).some(({ id }) => id === dragId);
  }

  function getRowTarget(event, row) {
    const bounds = event.currentTarget.getBoundingClientRect();
    const before = event.clientY - bounds.top <= bounds.height * 0.28;
    return before
      ? { rowId: row.item.id, parentId: row.actualParentId, beforeId: row.item.id, mode: 'before' }
      : { rowId: row.item.id, parentId: row.item.id, mode: 'inside' };
  }

  function aim(event, next) {
    if (!validTarget(next.parentId, next.beforeId)) {
      if (target) setTarget(null);
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    if (target?.rowId !== next.rowId || target?.mode !== next.mode) setTarget(next);
  }

  function drop(event, next) {
    if (!validTarget(next.parentId, next.beforeId)) return;
    event.preventDefault();
    onMove(dragId, next.parentId, next.beforeId);
    clearDrag();
  }

  const rootTarget = { rowId: null, parentId: null, mode: 'root' };
  const groupStates = statuses.map((status) => ({ status, rows: groups.get(status.id) }));
  if (rows.length === 0) return <ViewEmpty title="No items to show" detail="Create an item or change the current filters." />;

  return <div className="work-list">
    {dragId && <div className="work-drag-guide">
      <Move size={15} aria-hidden="true" />
      <span>Drop on the top edge to place before an item, or on its body to move inside.</span>
      <span className={`work-root-drop${target?.mode === 'root' ? ' work-root-drop--active' : ''}`} onDragOver={(event) => aim(event, rootTarget)} onDragLeave={() => setTarget(null)} onDrop={(event) => drop(event, rootTarget)}>Workspace root</span>
    </div>}
    <div className="work-list-scroll">
      <table className="work-table" aria-label="Work items by status">
        <colgroup><col className="work-col-name" /><col className="work-col-owner" /><col className="work-col-priority" /><col className="work-col-due" /><col className="work-col-status" /></colgroup>
        <thead><tr><th scope="col">Name</th><th scope="col">Owner</th><th scope="col">Priority</th><th scope="col">Due date</th><th scope="col">Status</th></tr></thead>
        {groupStates.map(({ status, rows: groupRows }) => {
          const expanded = !closedGroups.has(status.id);
          return <tbody key={status.id}>
            <tr className="work-group-row"><th scope="rowgroup" colSpan={5}>
              <div className="work-group" style={{ '--status-color': status.color }}>
                <Toggle expanded={expanded} label={`${expanded ? 'Collapse' : 'Expand'} ${status.name}`} onClick={() => toggle(setClosedGroups, status.id)} />
                <span className="work-status-dot" aria-hidden="true" />
                <span className="work-group-name">{status.name}</span>
                <span className="work-group-count">{groupRows.length}</span>
                {onCreate && <button type="button" className="work-group-add" aria-label={`Add item to ${status.name}`} title={`Add item to ${status.name}`} onClick={() => onCreate({ statusId: status.id })}><Plus size={16} /></button>}
              </div>
            </th></tr>
            {expanded && visibleRows(groupRows, closedParents).map((row) => {
              const { item, depth, hasChildren, lineage } = row;
              const itemExpanded = !closedParents.has(item.id);
              const active = selectedId === item.id;
              const dropMode = target?.rowId === item.id ? target.mode : '';
              return <tr key={item.id} className={`work-item-row${active ? ' work-item-row--selected' : ''}${dragId === item.id ? ' work-item-row--dragging' : ''}${dropMode ? ` work-item-row--drop-${dropMode}` : ''}`}
                onDragOver={dragId ? (event) => aim(event, getRowTarget(event, row)) : undefined}
                onDragLeave={dragId ? (event) => { if (!event.currentTarget.contains(event.relatedTarget)) setTarget(null); } : undefined}
                onDrop={dragId ? (event) => drop(event, getRowTarget(event, row)) : undefined}>
                <td>
                  <div className="work-item-name" style={{ '--depth': Math.min(depth, 6) }}>
                    {onMove && <span className="work-drag-handle" draggable onDragStart={(event) => startDrag(event, item.id)} onDragEnd={clearDrag} title="Drag to move or reorder" aria-hidden="true"><GripVertical size={14} /></span>}
                    <div className="work-item-indent" aria-hidden="true" />
                    {hasChildren
                      ? <Toggle expanded={itemExpanded} label={`${itemExpanded ? 'Collapse' : 'Expand'} children of ${item.title}`} onClick={() => toggle(setClosedParents, item.id)} />
                      : <span className="work-toggle-space" />}
                    <TypeIcon kind={item.kind} />
                    <button type="button" className="work-item-open" onClick={() => onOpen(item.id)} aria-current={active ? 'true' : undefined} title={[...lineage].reverse().map(({ title }) => title).concat(item.title).join(' / ')}>
                      <span className="work-item-title">{item.title}</span>
                    </button>
                    <span className="work-item-key">{item.key}</span>
                  </div>
                </td>
                <td><AssigneeBadge member={membersById.get(item.assigneeId)} /></td>
                <td><PriorityBadge priority={item.priority} /></td>
                <td><WorkDate date={item.dueDate} /></td>
                <td><StatusControl item={item} statuses={statuses} status={statusById.get(item.statusId)} onStatus={onStatus} /></td>
              </tr>;
            })}
          </tbody>;
        })}
      </table>
    </div>
  </div>;
}
