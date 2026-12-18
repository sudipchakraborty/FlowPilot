import { useEffect, useRef, useState } from 'react';
import { AlertCircle, Check, FolderKanban, PenLine, Plus, X } from 'lucide-react';
import WorkViews from './work/WorkViews';
import ItemEditor, { ItemFormDialog, MoveDialog } from './editor/ItemEditor';
import { Sidebar, Topbar } from './workspace/Navigation';
import { Summary, WorkHeader } from './workspace/WorkHeader';
import { WorkspaceSearch } from './workspace/WorkspaceSearch';
import { WorkspaceSettings } from './workspace/WorkspaceSettings';
import { descendantIds, dueSoonPredicate, emptyFilters, filterItems } from './workspace/model';
import { useWorkspace } from './workspace/useWorkspace';

/** @brief FlowPilot's workspace shell and composition root for item views and editing. */
export default function App() {
  const { state, loadError, reload, dispatch } = useWorkspace();
  const [view, setView] = useState('list');
  const [projectId, setProjectId] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [filters, setFilters] = useState(emptyFilters);
  const [dialog, setDialog] = useState(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [notice, setNotice] = useState(null);
  const noticeTimeout = useRef(null);

  useEffect(() => {
    function onKeyDown(event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        if (!selectedId) setDialog((current) => current ?? { type: 'search' });
      }
      if (event.key === 'Escape') setMobileOpen(false);
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selectedId]);

  useEffect(() => () => clearTimeout(noticeTimeout.current), []);

  function announce(message, error = false) {
    clearTimeout(noticeTimeout.current);
    setNotice({ message, error });
    noticeTimeout.current = setTimeout(() => setNotice(null), error ? 9000 : 4500);
  }

  function navigate(nextView, nextProjectId = null) {
    setView(nextView);
    setProjectId(nextProjectId);
    setFilters(emptyFilters);
    setSelectedId(null);
    setMobileOpen(false);
    window.scrollTo(0, 0);
  }

  async function quickAction(action, success) {
    try {
      await dispatch(action);
      announce(success);
      return true;
    } catch (error) {
      announce(error.message, true);
      return false;
    }
  }

  if (!state) {
    return (
      <main className="app-loading">
        <img src="/flowpilot.svg" alt="" width="48" height="48" />
        <h1>FlowPilot</h1>
        {loadError ? <><p role="alert">{loadError}</p><button className="button primary" onClick={() => void reload()}>Retry</button></>
          : <p role="status">Opening your workspace…</p>}
      </main>
    );
  }

  const { items, statuses, members, activity, workspace } = state;
  const projects = items.filter((item) => item.kind === 'project');
  const project = projects.find((item) => item.id === projectId);
  const scope = project ? descendantIds(items, project.id) : null;
  const scopedItems = scope ? items.filter((item) => scope.has(item.id)) : items;
  const dueSoon = dueSoonPredicate();
  const visibleItems = filterItems(scopedItems, filters, dueSoon);
  const scopedActivity = scope ? activity.filter((entry) => (
    entry.projectIds ? entry.projectIds.includes(project.id) : entry.itemId === project.id || scope.has(entry.itemId)
  )) : activity;
  const selected = items.find((item) => item.id === selectedId);
  const movedItem = dialog?.type === 'move' ? items.find((item) => item.id === dialog.id) : null;
  const isSettings = view === 'settings';
  const showProjectStart = view === 'list' && projectId === null && items.length === 0 && !Object.values(filters).some(Boolean);
  const pageName = isSettings ? 'Workspace settings' : project?.title ?? (view === 'activity' ? 'Activity' : 'All work');
  const closeDialog = () => setDialog(null);

  function createItem(overrides = {}) {
    setMobileOpen(false);
    setDialog({ type: 'create', defaults: {
      parentId: project?.id ?? null,
      kind: 'task',
      statusId: filters.statusId || statuses[0]?.id,
      assigneeId: filters.assigneeId && filters.assigneeId !== 'unassigned' ? filters.assigneeId : null,
      priority: filters.priority || 'medium',
      ...overrides,
    } });
  }

  function createProject() {
    createItem({ kind: 'project', parentId: null });
  }

  return (
    <div className="app-shell">
      <Sidebar workspace={workspace} projects={projects} scopeId={project?.id} view={view} onNavigate={navigate}
        onCreateProject={createProject} mobileOpen={mobileOpen} onClose={() => setMobileOpen(false)} />
      <div className="app-body">
        <Topbar workspace={workspace} pageName={pageName} onHome={() => navigate('list')}
          onMenu={() => setMobileOpen(true)} onSearch={() => setDialog({ type: 'search' })} />
        <main className="work-page">
          <header className="page-heading">
            <div className="page-heading-copy">
              {project && <span className="page-project-icon"><FolderKanban size={24} strokeWidth={1.7} /></span>}
              <div>
                <h1>{pageName}</h1>
                {project?.description && <p>{project.description}</p>}
                {!project && !isSettings && view !== 'activity' && <p>{projects.length} {projects.length === 1 ? 'project' : 'projects'} in {workspace.name}</p>}
              </div>
            </div>
            {!isSettings && <div className="page-actions">
              {project && <button className="button" onClick={() => setSelectedId(project.id)}><PenLine size={16} /> Edit project</button>}
              <button className={showProjectStart ? 'button' : 'button primary'} onClick={() => createItem()}><Plus size={18} /> New item</button>
            </div>}
          </header>

          {isSettings ? <WorkspaceSettings state={state} onAction={dispatch} /> : (
            <>
              {view !== 'activity' && !showProjectStart && <Summary items={scopedItems} statuses={statuses} dueSoon={dueSoon} filters={filters} onFilter={setFilters} />}
              <WorkHeader key={project?.id ?? 'workspace'} view={view} onView={setView} state={state} filters={filters} onFilter={setFilters}
                visibleCount={visibleItems.length} scopedCount={scopedItems.length} />
              {showProjectStart ? (
                <section className="project-start" aria-labelledby="project-start-heading">
                  <span className="page-project-icon project-start-icon"><FolderKanban size={26} strokeWidth={1.75} aria-hidden="true" /></span>
                  <h2 id="project-start-heading">Start with a project</h2>
                  <p>Open your new project from the sidebar to add epics and tasks.</p>
                  <button className="button primary" onClick={createProject}><Plus size={18} aria-hidden="true" /> Create project</button>
                </section>
              ) : <WorkViews view={view} items={visibleItems} statuses={statuses} members={members} activity={scopedActivity}
                allItems={items} showHierarchy selectedId={selectedId}
                onOpen={setSelectedId} onCreate={createItem}
                onStatus={(id, statusId) => quickAction({ type: 'updateItem', id, patch: { statusId } }, 'Status updated.')}
                onMove={(id, parentId, beforeId) => quickAction({ type: 'moveItem', id, parentId, beforeId }, 'Work item moved.')} />}
            </>
          )}
        </main>
      </div>

      {selected && <ItemEditor key={selected.id} item={selected} state={state} onAction={dispatch}
        onClose={() => setSelectedId(null)} onCreate={createItem} onOpen={setSelectedId} onMove={(id) => setDialog({ type: 'move', id })} />}
      {dialog?.type === 'search' && <WorkspaceSearch items={items} onClose={closeDialog} onOpen={setSelectedId} />}
      {dialog?.type === 'create' && <ItemFormDialog defaults={dialog.defaults} state={state} onClose={closeDialog} onAction={dispatch} />}
      {movedItem && <MoveDialog item={movedItem} state={state} onClose={closeDialog} onAction={async (action) => {
        const snapshot = await dispatch(action);
        announce(`${movedItem.key} moved.`);
        return snapshot;
      }} />}

      {notice && (
        <div className={`app-notice${notice.error ? ' error' : ''}`} role={notice.error ? 'alert' : 'status'}>
          {notice.error ? <AlertCircle size={19} /> : <Check size={19} />}<span>{notice.message}</span>
          <button className="icon-button" onClick={() => setNotice(null)} aria-label="Dismiss notification"><X size={17} /></button>
        </div>
      )}
    </div>
  );
}
