import {
  ArrowDown, ArrowUp, CheckSquare, ChevronDown, ChevronsUp, CircleDashed,
  CornerDownRight, FolderKanban, Minus, UserRound, Zap,
} from 'lucide-react';
import { dateLabel } from './workModel.mjs';

const kindInfo = {
  project: { Icon: FolderKanban, label: 'Project' },
  epic: { Icon: Zap, label: 'Epic' },
  task: { Icon: CheckSquare, label: 'Task' },
  subtask: { Icon: CornerDownRight, label: 'Subtask' },
};

const priorityInfo = {
  urgent: { Icon: ChevronsUp, label: 'Urgent' },
  high: { Icon: ArrowUp, label: 'High' },
  medium: { Icon: Minus, label: 'Medium' },
  low: { Icon: ArrowDown, label: 'Low' },
};

/** @brief Shows the work item's type and exposes its name to assistive technology. */
export function TypeIcon({ kind }) {
  const { Icon, label } = kindInfo[kind] ?? kindInfo.task;
  return <span className={`work-kind work-kind--${kind}`} aria-label={label} role="img" title={label}>
    <Icon size={15} aria-hidden="true" />
  </span>;
}

export function PriorityBadge({ priority }) {
  const { Icon, label } = priorityInfo[priority] ?? priorityInfo.medium;
  return <span className={`work-priority work-priority--${priority}`}>
    <Icon size={13} strokeWidth={2.4} aria-hidden="true" /> {label}
  </span>;
}

export function AssigneeBadge({ member, showName = true }) {
  if (!member) return showName
    ? <span className="work-assignee work-assignee--empty"><UserRound size={15} />Unassigned</span>
    : <span className="work-assignee work-assignee--empty" title="Unassigned" aria-label="Unassigned"><UserRound size={16} /></span>;
  return <span className="work-assignee" title={member.name} aria-label={member.name}>
    <span className="work-avatar" aria-hidden="true" style={{ '--member-color': member.color }}>
      {member.initials || member.name.slice(0, 2).toUpperCase()}
    </span>
    {showName && <span className="work-assignee-name">{member.name}</span>}
  </span>;
}

export function WorkDate({ date }) {
  return date ? <time className="work-date" dateTime={date} title={date}>{dateLabel(date)}</time> : <span className="work-dash">—</span>;
}

/** @brief A keyboard-accessible workflow selector that also serves as a status badge. */
export function StatusControl({ item, statuses, status, onStatus }) {
  if (!status) return <span className="work-dash">—</span>;
  return <span className="work-status" style={{ '--status-color': status.color }}>
    <span className="work-status-dot" aria-hidden="true" />
    {onStatus ? <>
      <select aria-label={`Status for ${item.title}`} value={item.statusId} onChange={(event) => onStatus(item.id, event.target.value)}>
        {statuses.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
      </select>
      <ChevronDown size={12} className="work-status-chevron" aria-hidden="true" />
    </> : status.name}
  </span>;
}

export function ViewEmpty({ title, detail, Icon = CircleDashed }) {
  return <div className="work-empty">
    <span className="work-empty-icon"><Icon size={22} aria-hidden="true" /></span>
    <strong>{title}</strong>
    {detail && <p>{detail}</p>}
  </div>;
}
