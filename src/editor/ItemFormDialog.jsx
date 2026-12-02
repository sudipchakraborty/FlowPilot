import { CirclePlus } from 'lucide-react';
import { useId, useMemo, useState } from 'react';
import { EditorModalHeader } from './EditorModalHeader.jsx';
import { ItemFields } from './ItemFields.jsx';
import { Overlay } from './Overlay.jsx';
import { getMoveOptions } from './editor-model.js';

/**
 * Form for adding an item to the workspace, seeded by the invoking view.
 * @param {object} props Defaults, workspace, close and mutation callbacks.
 */
export function ItemFormDialog({ defaults = {}, state, onClose, onAction }) {
  const titleId = useId();
  const [fields, setFields] = useState(() => ({
    title: '',
    kind: 'task',
    parentId: null,
    description: '',
    statusId: state.statuses[0]?.id ?? '',
    priority: 'medium',
    assigneeId: null,
    startDate: null,
    dueDate: null,
    ...defaults,
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const options = useMemo(() => getMoveOptions(state.items), [state.items]);
  const availableParent = fields.parentId === null || options.some(({ id }) => id === fields.parentId);

  function change(key, value) {
    setFields((current) => ({ ...current, [key]: value }));
  }

  async function submit(event) {
    event.preventDefault();
    if (busy || !availableParent) return;
    const title = fields.title.trim();
    if (!title) {
      setError('Enter a title for the item.');
      return;
    }
    setBusy(true);
    setError('');

    try {
      await onAction({ type: 'createItem', item: { ...fields, title } });
      onClose();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Overlay titleId={titleId} onClose={onClose} busy={busy}>
      <EditorModalHeader id={titleId} Icon={CirclePlus} title="Create item" onClose={onClose} busy={busy} />
      <form onSubmit={submit} className="editor-dialog-form">
        <div className="editor-modal-body">
          <ItemFields value={fields} statuses={state.statuses} members={state.members} onChange={change} focusTitle disabled={busy} />
          <label className="editor-field editor-parent-field">
            <span>Parent</span>
            <select disabled={busy} value={fields.parentId ?? ''} onChange={(event) => change('parentId', event.target.value || null)}>
              <option value="">Workspace root</option>
              {!availableParent && <option value={fields.parentId} disabled>Choose a new parent</option>}
              {options.map(({ id, key, path }) => <option key={id} value={id}>{path} ({key})</option>)}
            </select>
          </label>
          {error && <p className="editor-error" role="alert">{error}</p>}
        </div>
        <footer className="editor-footer">
          <button type="button" className="button" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" className="button primary" disabled={busy || !availableParent}>{busy ? 'Creating…' : 'Create item'}</button>
        </footer>
      </form>
    </Overlay>
  );
}
