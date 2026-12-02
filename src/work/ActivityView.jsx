import { Activity, CirclePlus, ClipboardList, MessageSquare, Move, Pencil, Settings, Trash2, Users } from 'lucide-react';
import { ViewEmpty } from './WorkItemParts.jsx';

const actionIcons = {
  created: CirclePlus, updated: Pencil, moved: Move, commented: MessageSquare, deleted: Trash2,
  workspaceUpdated: Settings, statusCreated: Settings, statusUpdated: Settings,
  memberCreated: Users, memberUpdated: Users,
};

/** @brief Displays the workspace audit trail and opens surviving references on request. */
export default function ActivityView({ activity, allItems, onOpen, selectedId }) {
  if (!activity.length) return <ViewEmpty Icon={Activity} title="No activity yet" detail="Updates to your work will appear here." />;
  const current = new Set(allItems.map(({ id }) => id));
  const timeFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

  return <ol className="work-activity" aria-label="Recent activity">
    {activity.map((entry) => {
      const Icon = actionIcons[entry.action] ?? ClipboardList;
      const date = new Date(entry.createdAt);
      const label = entry.itemTitle || 'Workspace';
      return <li className="work-activity-entry" key={entry.id}>
        <span className="work-event-icon"><Icon size={17} aria-hidden="true" /></span>
        <div className="work-event-body">
          {current.has(entry.itemId)
            ? <button type="button" className="work-event-title" onClick={() => onOpen(entry.itemId)} aria-current={selectedId === entry.itemId ? 'true' : undefined}>{label}</button>
            : <strong>{label}</strong>}
          <p>{entry.detail}</p>
        </div>
        {Number.isFinite(date.valueOf()) && <time dateTime={entry.createdAt}>{timeFormat.format(date)}</time>}
      </li>;
    })}
  </ol>;
}
