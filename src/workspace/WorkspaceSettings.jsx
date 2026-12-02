import { useState } from 'react';
import { CircleDot, Pencil, Plus, Users, X } from 'lucide-react';

function WorkspaceName({ name, onAction }) {
  const [draft, setDraft] = useState(name);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  async function submit(event) {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setError('');
    setMessage('');
    try {
      const snapshot = await onAction({ type: 'updateWorkspace', name: draft });
      setDraft(snapshot.workspace.name);
      setMessage('Workspace name saved.');
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="settings-section">
      <h2>General</h2>
      <form className="settings-form" onSubmit={submit}>
        <label><span>Workspace name</span><input required maxLength={100} value={draft} onChange={(event) => { setDraft(event.target.value); setMessage(''); }} /></label>
        <button className="button primary" disabled={saving || draft.trim() === name || !draft.trim()}>Save name</button>
      </form>
      {message && <p className="settings-feedback" role="status">{message}</p>}
      {error && <p className="settings-error" role="alert">{error}</p>}
    </section>
  );
}

/** @brief Reusable settings editor for color-coded statuses and assignees. */
function SettingsEntries({ type, title, Icon, entries, onAction }) {
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const label = type === 'saveStatus' ? 'status' : 'assignee';

  function edit(entry = { name: '', color: '#6057e8' }) {
    setError('');
    setMessage('');
    setDraft(entry);
  }

  async function save(event) {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setError('');
    try {
      await onAction({ type, id: draft.id, name: draft.name, color: draft.color });
      setDraft(null);
      setMessage(`${draft.name.trim()} saved.`);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="settings-section">
      <div className="settings-section-header">
        <h2><Icon size={19} />{title}</h2>
        <button className="button" onClick={() => edit()} disabled={saving}><Plus size={16} /> Add {label}</button>
      </div>
      <ul className="settings-entries">
        {entries.map((entry) => (
          <li key={entry.id}>
            <span className={`settings-token${entry.initials ? ' member' : ''}`} style={{ '--token-color': entry.color }}>{entry.initials}</span>
            <span>{entry.name}</span>
            <button className="icon-button" disabled={saving} aria-label={`Edit ${entry.name}`} title={`Edit ${entry.name}`} onClick={() => edit(entry)}><Pencil size={16} /></button>
          </li>
        ))}
      </ul>
      {draft && (
        <form className="settings-form" onSubmit={save}>
          <label><span>{draft.id ? `Edit ${label}` : `New ${label}`}</span><input required maxLength={100} value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
          <label className="color-field"><span>Color</span><input type="color" value={draft.color} onChange={(event) => setDraft({ ...draft, color: event.target.value })} /></label>
          <button className="button primary" disabled={saving || !draft.name.trim()}>Save</button>
          <button type="button" className="icon-button" disabled={saving} onClick={() => setDraft(null)} aria-label="Cancel editing"><X size={18} /></button>
        </form>
      )}
      {message && <p className="settings-feedback" role="status">{message}</p>}
      {error && <p className="settings-error" role="alert">{error}</p>}
    </section>
  );
}

/** @brief Workspace identity and lookup settings stored in the same revision as work items. */
export function WorkspaceSettings({ state, onAction }) {
  return (
    <div className="workspace-settings">
      <WorkspaceName name={state.workspace.name} onAction={onAction} />
      <SettingsEntries type="saveStatus" title="Workflow statuses" Icon={CircleDot} entries={state.statuses} onAction={onAction} />
      <SettingsEntries type="saveMember" title="Assignees" Icon={Users} entries={state.members} onAction={onAction} />
    </div>
  );
}
