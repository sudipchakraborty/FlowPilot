import { useMemo, useState } from 'react';
import { CalendarDays, MessageSquare, Plus } from 'lucide-react';
import { AssigneeBadge, PriorityBadge, StatusControl, TypeIcon, WorkDate } from './WorkItemParts.jsx';

/** @brief Workflow board. Moving between columns changes only the item's workflow status. */
export default function BoardView({
  items, allItems, statuses, membersById, onOpen, onCreate, onStatus, selectedId,
}) {
  const [dragId, setDragId] = useState(null);
  const [targetStatus, setTargetStatus] = useState(null);
  const itemById = useMemo(() => new Map(allItems.map((item) => [item.id, item])), [allItems]);
  const dragged = itemById.get(dragId);
  const groups = new Map(statuses.map(({ id }) => [id, []]));
  for (const item of items) groups.get(item.statusId)?.push(item);

  function clearDrag() {
    setDragId(null);
    setTargetStatus(null);
  }

  function startDrag(event, id) {
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('application/x-flowpilot-board-item', id);
    setDragId(id);
  }

  return <div className="work-board" aria-label="Board by status">
    {statuses.map((status) => {
      const group = groups.get(status.id);
      const acceptsDrop = dragged && status.id !== dragged.statusId;
      return <section key={status.id} className={`work-board-lane${targetStatus === status.id ? ' work-board-lane--active' : ''}`} aria-label={status.name}
        style={{ '--status-color': status.color }}
        onDragOver={acceptsDrop ? (event) => {
          event.preventDefault();
          event.dataTransfer.dropEffect = 'move';
          setTargetStatus(status.id);
        } : undefined}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setTargetStatus(null);
        }}
        onDrop={acceptsDrop ? (event) => {
          event.preventDefault();
          onStatus(dragId, status.id);
          clearDrag();
        } : undefined}>
        <div className="work-board-heading">
          <span className="work-status-dot" aria-hidden="true" />
          <h2>{status.name}</h2><span className="work-group-count">{group.length}</span>
          {onCreate && <button type="button" className="work-group-add" aria-label={`Add item to ${status.name}`} onClick={() => onCreate({ statusId: status.id })}><Plus size={16} /></button>}
        </div>
        <div className="work-board-cards">
          {group.map((item) => {
            const parent = itemById.get(item.parentId);
            const active = selectedId === item.id;
            return <article key={item.id} className={`work-card${active ? ' work-card--selected' : ''}${dragId === item.id ? ' work-card--dragging' : ''}`}
              draggable={Boolean(onStatus)} onDragStart={onStatus ? (event) => startDrag(event, item.id) : undefined} onDragEnd={clearDrag}>
              <div className="work-card-key"><TypeIcon kind={item.kind} />{item.key}</div>
              <button type="button" className="work-card-open" aria-current={active ? 'true' : undefined} onClick={() => onOpen(item.id)}>{item.title}</button>
              {parent && <p className="work-card-parent" title={`Under ${parent.title}`}>{parent.title}</p>}
              <div className="work-card-metadata">
                <PriorityBadge priority={item.priority} />
                {item.dueDate && <span className="work-card-date"><CalendarDays size={14} /><WorkDate date={item.dueDate} /></span>}
              </div>
              <div className="work-card-footer">
                <AssigneeBadge member={membersById.get(item.assigneeId)} />
                {item.comments?.length > 0 && <span className="work-card-comments" aria-label={`${item.comments.length} comments`}><MessageSquare size={14} />{item.comments.length}</span>}
              </div>
              {onStatus && <StatusControl item={item} statuses={statuses} status={status} onStatus={onStatus} />}
            </article>;
          })}
          {onCreate && <button type="button" className="work-board-add" onClick={() => onCreate({ statusId: status.id })}><Plus size={15} /> Add item</button>}
        </div>
      </section>;
    })}
  </div>;
}
