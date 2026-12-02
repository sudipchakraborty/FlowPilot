import { Activity, Box, ChevronRight, FolderKanban, LayoutList, Menu, Plus, Search, Settings, X } from 'lucide-react';

const projectColors = ['#6359d7', '#2483a0', '#ad5b27', '#2d8367', '#b44881'];

/** @brief Workspace navigation with project shortcuts and settings. */
export function Sidebar({ workspace, projects, scopeId, view, onNavigate, onCreateProject, mobileOpen, onClose }) {
  const entries = [
    { label: 'All work', icon: LayoutList, view: 'list' },
    { label: 'Activity', icon: Activity, view: 'activity' },
  ];

  return (
    <>
      {mobileOpen && <button className="mobile-overlay" onClick={onClose} aria-label="Close navigation" />}
      <aside className={`sidebar${mobileOpen ? ' is-open' : ''}`} aria-label="Workspace navigation">
        <button className="brand" onClick={() => onNavigate('list')} aria-label="FlowPilot home">
          <img src="/flowpilot.svg" width="34" height="34" alt="" />
          <span>FlowPilot</span>
        </button>
        <button className="icon-button mobile-close" onClick={onClose} aria-label="Close navigation"><X size={19} /></button>

        <div className="workspace-identity">
          <span className="workspace-icon"><Box size={18} strokeWidth={1.75} /></span>
          <div><strong>{workspace.name}</strong><small>Workspace</small></div>
        </div>

        <nav className="nav-groups">
          <div className="nav-group">
            <div className="nav-label">Workspace</div>
            {entries.map(({ label, icon: Icon, view: entryView }) => {
              const active = !scopeId && (entryView === 'activity' ? view === 'activity' : !['activity', 'settings'].includes(view));
              return (
                <button key={entryView} className={`nav-item${active ? ' active' : ''}`} aria-current={active ? 'page' : undefined}
                  onClick={() => onNavigate(entryView)}>
                  <Icon size={17} strokeWidth={1.8} /><span>{label}</span>
                </button>
              );
            })}
          </div>

          <div className="nav-group project-navigation">
            <div className="nav-label project-label"><span>Projects</span>
              <button className="icon-button" onClick={onCreateProject} aria-label="Create project" title="Create project"><Plus size={16} /></button>
            </div>
            {projects.map((project, index) => (
              <button key={project.id} className={`nav-item project-link${scopeId === project.id ? ' active' : ''}`}
                aria-current={scopeId === project.id ? 'page' : undefined} onClick={() => onNavigate('list', project.id)} title={project.title}>
                <span className="project-icon" style={{ '--project-color': projectColors[index % projectColors.length] }}>
                  <FolderKanban size={14} strokeWidth={1.85} />
                </span>
                <span>{project.title}</span>
              </button>
            ))}
            {!projects.length && <button className="nav-item" onClick={onCreateProject}><Plus size={16} /> Add a project</button>}
          </div>
        </nav>

        <div className="sidebar-bottom">
          <button className={`nav-item${view === 'settings' ? ' active' : ''}`} aria-current={view === 'settings' ? 'page' : undefined}
            aria-label="Workspace settings" onClick={() => onNavigate('settings')}><Settings size={17} strokeWidth={1.8} /><span>Settings</span></button>
        </div>
      </aside>
    </>
  );
}

/** @brief Workspace heading path and keyboard-accessible global search control. */
export function Topbar({ workspace, pageName, onSearch, onMenu, onHome }) {
  return (
    <header className="topbar">
      <div className="topbar-left">
        <button className="icon-button mobile-menu" onClick={onMenu} aria-label="Open navigation"><Menu size={20} /></button>
        <div className="topbar-path" aria-label="Current location">
          <button onClick={onHome}>{workspace.name}</button>
          <ChevronRight size={13} aria-hidden="true" />
          <span aria-current="page">{pageName}</span>
        </div>
      </div>
      <button className="search-trigger" onClick={onSearch} aria-label="Search workspace" aria-keyshortcuts="Control+K Meta+K">
        <Search size={17} strokeWidth={1.85} /><span>Search workspace</span><kbd>Ctrl K</kbd>
      </button>
    </header>
  );
}
