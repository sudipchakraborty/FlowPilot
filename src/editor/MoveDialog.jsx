import { FolderTree, Search, Workflow } from 'lucide-react';
import { useId, useMemo, useState } from 'react';
import { EditorModalHeader } from './EditorModalHeader.jsx';
import { KindIcon } from './ItemFields.jsx';
import { Overlay } from './Overlay.jsx';
import { getDescendantIds, getMoveOptions, getNextSiblingId, itemKinds } from './editor-model.js';

/**
 * Moves or reorders an item using a parent and a sibling insertion position.
 * @param {object} props Active item, workspace, close and mutation callbacks.
 */
export function MoveDialog({ item, state, onClose, onAction }) {
  const titleId = useId();
  const radioName = useId();
  const { items } = state;
  const [query, setQuery] = useState('');
  const [parentId, setParentId] = useState(item.parentId);
  const [beforeId, setBeforeId] = useState(() => getNextSiblingId(items, item));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const options = useMemo(() => getMoveOptions(items, item.id), [item.id, items]);
  const descendantCount = useMemo(() => getDescendantIds(items, item.id).size, [item.id, items]);
  const selectedParent = options.find(({ id }) => id === parentId);
  const availableParent = parentId === null || Boolean(selectedParent);
  const siblings = items.filter((candidate) => candidate.parentId === parentId && candidate.id !== item.id);
  const availablePosition = beforeId === '' || siblings.some(({ id }) => id === beforeId);
  const originalBeforeId = getNextSiblingId(items, item);
  const unchanged = item.parentId === parentId && originalBeforeId === beforeId;
  const searchTerms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const destinations = options.filter(({ key, kind, path }) => matches(`${path} ${key} ${itemKinds[kind]}`, searchTerms));
  const rootVisible = matches(`Workspace root ${state.workspace.name}`, searchTerms);

  function selectParent(id) {
    setParentId(id);
    setBeforeId(id === item.parentId ? originalBeforeId : '');
  }

  async function submit(event) {
    event.preventDefault();
    if (busy || unchanged || !availableParent || !availablePosition) return;
    setBusy(true);
    setError('');

    try {
      const action = { type: 'moveItem', id: item.id, parentId };
      if (beforeId) action.beforeId = beforeId;
      await onAction(action);
      onClose();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  function destination({ id, title, detail, icon }) {
    const selected = parentId === id;

    return (
      <label className={`editor-destination${selected ? ' is-selected' : ''}`} key={id ?? 'workspace-root'}>
        <span className="editor-destination-icon">{icon}</span>
        <span className="editor-destination-text"><strong>{title}</strong><span title={detail}>{detail}</span></span>
        <input type="radio" name={radioName} checked={selected} onChange={() => selectParent(id)} disabled={busy} />
      </label>
    );
  }

  return (
    <Overlay titleId={titleId} onClose={onClose} busy={busy}>
      <EditorModalHeader id={titleId} Icon={Workflow} title="Move item" description={`${item.key} · ${item.title}`} onClose={onClose} busy={busy} />
      <form onSubmit={submit} className="editor-dialog-form">
        <div className="editor-modal-body editor-move-body">
          <div className="editor-move-note">
            <FolderTree size={17} aria-hidden="true" />
            <p>{descendantCount ? `${descendantCount} ${descendantCount === 1 ? 'descendant moves' : 'descendants move'} with this item. ` : ''}The item keeps its key, type, and comments.</p>
          </div>
          <fieldset className="editor-destination-picker" disabled={busy}>
            <legend>New parent</legend>
            <label className="editor-search">
              <Search size={17} aria-hidden="true" />
              <input type="search" value={query} data-editor-focus="" onChange={(event) => setQuery(event.target.value)} placeholder="Search by name, path, or key" aria-label="Search destinations" />
            </label>
            <div className="editor-destinations">
              {rootVisible && destination({ id: null, title: 'Workspace root', detail: state.workspace.name, icon: <FolderTree aria-hidden="true" size={17} /> })}
              {destinations.map(({ id, title, path, key, kind }) => destination({ id, title, detail: `${path} · ${key}`, icon: <KindIcon kind={kind} size={17} /> }))}
              {!rootVisible && destinations.length === 0 && <p className="editor-no-destinations">No matching destinations.</p>}
            </div>
          </fieldset>
          <label className="editor-field">
            <span>Place under {selectedParent?.title ?? 'Workspace root'}</span>
            <select disabled={busy || !availableParent} value={beforeId} onChange={(event) => setBeforeId(event.target.value)}>
              <option value="">At the end</option>
              {!availablePosition && <option value={beforeId} disabled>Choose a new position</option>}
              {siblings.map(({ id, title, key }) => <option key={id} value={id}>Before {title} ({key})</option>)}
            </select>
          </label>
          {error && <p className="editor-error" role="alert">{error}</p>}
        </div>
        <footer className="editor-footer">
          <button type="button" className="button" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" className="button primary" disabled={busy || unchanged || !availableParent || !availablePosition}>{busy ? 'Moving…' : 'Move item'}</button>
        </footer>
      </form>
    </Overlay>
  );
}

function matches(label, searchTerms) {
  const normalized = label.toLocaleLowerCase();
  return searchTerms.every((term) => normalized.includes(term));
}
