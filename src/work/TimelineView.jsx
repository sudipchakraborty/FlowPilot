import { useMemo } from 'react';
import { CalendarRange } from 'lucide-react';
import { dateLabel, timelineScale } from './workModel.mjs';
import { TypeIcon, ViewEmpty } from './WorkItemParts.jsx';

function TimelineTitle({ item, onOpen, active }) {
  return <button type="button" className="work-timeline-title" onClick={() => onOpen(item.id)} aria-current={active ? 'true' : undefined}>
    <TypeIcon kind={item.kind} /><span title={item.title}>{item.title}</span>
  </button>;
}

function DateMarkers({ markers, origin, dayCount, showLabels = false }) {
  return markers.map((offset) => <span key={offset} className="work-timeline-marker" style={{ left: `${offset / dayCount * 100}%` }} aria-hidden={!showLabels}>
    {showLabels ? dateLabel(origin + offset) : null}
  </span>);
}

/** @brief Date-only timeline with an inclusive bar for each scheduled work item. */
export default function TimelineView({ items, statuses, onOpen, selectedId }) {
  const scale = useMemo(() => timelineScale(items), [items]);
  const statusById = new Map(statuses.map((status) => [status.id, status]));
  if (!items.length) return <ViewEmpty Icon={CalendarRange} title="No items to schedule" detail="Add work to plan it on the timeline." />;

  return <div className="work-timeline">
    {scale.scheduled.length > 0 && <div className="work-timeline-scroll" tabIndex={0} aria-label="Scrollable schedule">
      <div className="work-timeline-grid">
        <div className="work-timeline-row work-timeline-head"><span>Work item</span><div className="work-timeline-track"><DateMarkers {...scale} showLabels /></div></div>
        {scale.scheduled.map(({ item, start, end }) => {
          const color = statusById.get(item.statusId)?.color;
          const left = (start - scale.origin) / scale.dayCount * 100;
          const width = (end - start + 1) / scale.dayCount * 100;
          const dates = start === end ? dateLabel(start) : `${dateLabel(start)} – ${dateLabel(end)}`;
          const active = selectedId === item.id;
          return <div className={`work-timeline-row${active ? ' work-timeline-row--selected' : ''}`} key={item.id}>
            <TimelineTitle item={item} onOpen={onOpen} active={active} />
            <div className="work-timeline-track">
              <DateMarkers {...scale} />
              <button type="button" className="work-timeline-bar" title={`${item.title} · ${dates}`} aria-label={`${item.title}, ${dates}`} onClick={() => onOpen(item.id)} style={{ left: `${left}%`, width: `${width}%`, '--status-color': color }}>
                {width > 12 ? dates : null}
              </button>
            </div>
          </div>;
        })}
      </div>
    </div>}
    {scale.unscheduled.length > 0 && <section className="work-timeline-unscheduled">
      <h2><CalendarRange size={16} /> Unscheduled <span className="work-group-count">{scale.unscheduled.length}</span></h2>
      <ul>{scale.unscheduled.map((item) => <li key={item.id}><TimelineTitle item={item} onOpen={onOpen} active={selectedId === item.id} /></li>)}</ul>
    </section>}
  </div>;
}
