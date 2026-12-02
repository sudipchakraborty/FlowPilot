import { useMemo } from 'react';
import ActivityView from './ActivityView.jsx';
import BoardView from './BoardView.jsx';
import ListView from './ListView.jsx';
import TimelineView from './TimelineView.jsx';
import './work.css';

const views = { list: ListView, board: BoardView, timeline: TimelineView, activity: ActivityView };
const empty = Object.freeze([]);

/**
 * @brief Renders the selected workspace view with application state supplied by its host.
 * @param {object} props Items, workflow, people, activity and command callbacks.
 * @returns {JSX.Element} The selected work surface.
 */
export default function WorkViews({ view, items = empty, allItems = items, members = empty, statuses = empty, activity = empty, ...callbacks }) {
  const membersById = useMemo(() => new Map(members.map((member) => [member.id, member])), [members]);
  const View = views[view] ?? ListView;
  return <View items={items} allItems={allItems} statuses={statuses} activity={activity} membersById={membersById} {...callbacks} />;
}
