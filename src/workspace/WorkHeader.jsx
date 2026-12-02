import { Activity, CalendarClock, CalendarRange, CheckCheck, CircleDot, Layers3, LayoutList, GalleryHorizontal, SlidersHorizontal, X } from 'lucide-react';
import { emptyFilters, priorities } from './model';

const views = [
  { id: 'list', name: 'List', icon: LayoutList },
  { id: 'board', name: 'Board', icon: GalleryHorizontal },
  { id: 'timeline', name: 'Timeline', icon: CalendarRange },
  { id: 'activity', name: 'Activity', icon: Activity },
];

/** @brief Summary metrics that toggle the corresponding filter in the current scope. */
export function Summary({ items, statuses, dueSoon, filters, onFilter }) {
  const inProgress = statuses.find((status) => status.id === 'in-progress');
  const done = statuses.find((status) => status.id === 'done');
  const cards = [
    { label: 'Total items', count: items.length, icon: Layers3, tone: 'violet', filter: emptyFilters },
    inProgress && { label: inProgress.name, count: items.filter((item) => item.statusId === inProgress.id).length,
      icon: CircleDot, tone: 'blue', filter: { ...emptyFilters, statusId: inProgress.id } },
    done && { label: done.name, count: items.filter((item) => item.statusId === done.id).length,
      icon: CheckCheck, tone: 'green', filter: { ...emptyFilters, statusId: done.id } },
    { label: 'Due in 7 days', count: items.filter(dueSoon).length, icon: CalendarClock, tone: 'orange', filter: { ...emptyFilters, dueSoon: true } },
  ].filter(Boolean);

  return (
    <div className="summary" aria-label="Work summary">
      {cards.map(({ label, count, icon: Icon, tone, filter }) => {
        const pressed = (filter.statusId || filter.dueSoon)
          ? Object.keys(emptyFilters).every((key) => filter[key] === filters[key])
          : undefined;
        return (
          <button className={`summary-card tone-${tone}`} key={tone} aria-pressed={pressed}
            onClick={() => onFilter(pressed ? emptyFilters : filter)}>
            <span className="summary-icon"><Icon size={21} strokeWidth={1.8} /></span>
            <span className="summary-copy"><span>{label}</span><strong>{count}</strong></span>
          </button>
        );
      })}
    </div>
  );
}

/** @brief View switcher and non-destructive workspace filters. */
export function WorkHeader({ view, onView, state, filters, onFilter, visibleCount, scopedCount }) {
  const activeCount = Object.keys(emptyFilters).filter((key) => filters[key] !== emptyFilters[key]).length;
  const change = (key, value) => onFilter({ ...filters, [key]: value });

  return (
    <div className="work-toolbar">
      <nav className="view-tabs" aria-label="Work views">
        {views.map(({ id, name, icon: Icon }) => (
          <button key={id} className={`view-tab${view === id ? ' active' : ''}`} aria-current={view === id ? 'page' : undefined}
            onClick={() => onView(id)}><Icon size={17} strokeWidth={1.85} /><span>{name}</span></button>
        ))}
      </nav>
      {view !== 'activity' && (
        <div className="toolbar-actions">
          <span className="result-count" aria-live="polite">{activeCount ? `${visibleCount} of ${scopedCount}` : scopedCount} {scopedCount === 1 ? 'item' : 'items'}</span>
          {activeCount > 0 && <button className="icon-button clear-filters" onClick={() => onFilter(emptyFilters)} aria-label="Clear filters" title="Clear filters"><X size={16} /></button>}
          <details className="filter-menu">
            <summary className={`button${activeCount ? ' is-filtered' : ''}`}><SlidersHorizontal size={16} /><span>Filter</span>{activeCount > 0 && <span className="filter-count">{activeCount}</span>}</summary>
            <div className="filter-content">
              <label>Status<select value={filters.statusId} onChange={(event) => change('statusId', event.target.value)}>
                <option value="">Any status</option>{state.statuses.map((status) => <option key={status.id} value={status.id}>{status.name}</option>)}
              </select></label>
              <label>Assignee<select value={filters.assigneeId} onChange={(event) => change('assigneeId', event.target.value)}>
                <option value="">Anyone</option><option value="unassigned">Unassigned</option>
                {state.members.map((member) => <option key={member.id} value={member.id}>{member.name}</option>)}
              </select></label>
              <label>Priority<select value={filters.priority} onChange={(event) => change('priority', event.target.value)}>
                <option value="">Any priority</option>{priorities.map((priority) => <option key={priority} value={priority}>{priority[0].toUpperCase() + priority.slice(1)}</option>)}
              </select></label>
              <label className="filter-check"><input type="checkbox" checked={filters.dueSoon} onChange={(event) => change('dueSoon', event.target.checked)} /> Due in 7 days</label>
              <button className="button" onClick={(event) => { event.currentTarget.closest('details').open = false; }}>Done</button>
            </div>
          </details>
        </div>
      )}
    </div>
  );
}
