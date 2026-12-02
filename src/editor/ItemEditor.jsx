import {
  ChevronRight, FolderTree, MessageSquare, Plus, Trash2, Workflow, X,
} from 'lucide-react';
import { useId, useState } from 'react';
import { DiscardDraftDialog } from './DiscardDraftDialog.jsx';
import { ItemFields, KindIcon } from './ItemFields.jsx';
import { Overlay } from './Overlay.jsx';
import { formatCommentDate, getDescendantIds, getItemPath, itemKinds } from './editor-model.js';

export { ItemFormDialog } from './ItemFormDialog.jsx';
export { MoveDialog } from './MoveDialog.jsx';

const childKinds = { project: 'epic', epic: 'task', task: 'subtask', subtask: 'subtask' };

/**
 * Displays an item's fields, relationships, and discussion in a side panel.
 * @param {object} props Active item, workspace, navigation and mutation callbacks.
 */
export default function ItemEditor(props) {
  if (!props.item) return null;
  return <ItemPanel key={props.item.id} {...props} />;
}

function ItemPanel({ item, state, onClose, onAction, onCreate, onOpen, onMove }) {
  const titleId = useId();
  const deleteTitleId = useId();
  const [changes, setChanges] = useState({});
  const [comment, setComment] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [leaveIntent, setLeaveIntent] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState(null);
  const fields = { ...item, ...changes };
  const dirty = Object.keys(changes).length > 0;
  const hasDraft = dirty || Boolean(comment.trim());
  const path = getItemPath(state.items, item.id);
  const children = state.items.filter(({ parentId }) => parentId === item.id);
  const descendantCount = confirmDelete ? getDescendantIds(state.items, item.id).size : 0;
  const status = state.statuses.find(({ id }) => id === item.statusId);
  const comments = item.comments.toSorted((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt));

  function leaveItem(nextId) {
    if (nextId === null) onClose();
    else onOpen(nextId);
  }

  function requestLeave(nextId = null) {
    if (busy) return;
    if (hasDraft) setLeaveIntent({ nextId });
    else leaveItem(nextId);
  }

  function change(key, value) {
    setChanges((current) => {
      const next = { ...current };
      if (value === item[key]) delete next[key];
      else next[key] = value;
      return next;
    });
  }

  async function mutate(section, action, success) {
    if (busy) return;
    setBusy(section);
    setError(null);
    try {
      await onAction(action);
      success();
    } catch (failure) {
      setError({ section, message: failure.message });
    } finally {
      setBusy('');
    }
  }

  function updateItem(event) {
    event.preventDefault();
    if (!dirty) return;
    const title = fields.title.trim();
    if (!title) {
      setError({ section: 'fields', message: 'Enter a title for the item.' });
      return;
    }

    const patch = { ...changes };
    if (Object.hasOwn(patch, 'title')) patch.title = title;
    void mutate('fields', { type: 'updateItem', id: item.id, patch }, () => setChanges({}));
  }

  function addComment(event) {
    event.preventDefault();
    const body = comment.trim();
    if (!body) return;
    void mutate('comment', { type: 'addComment', id: item.id, body }, () => setComment(''));
  }

  function deleteItem() {
    void mutate('delete', { type: 'deleteItem', id: item.id }, onClose);
  }

  function inlineError(section) {
    return error?.section === section && <p className="editor-error" role="alert">{error.message}</p>;
  }

  return (<>
    <Overlay titleId={titleId} onClose={requestLeave} side busy={Boolean(busy)} dismissOnBackdrop={!hasDraft && !confirmDelete}>
      <div className="editor-panel-header">
        <div className="editor-panel-top">
          <span className="editor-item-label"><KindIcon kind={item.kind} /> {item.key} <span aria-hidden="true">·</span> {itemKinds[item.kind]}</span>
          <button type="button" className="icon-button editor-close" aria-label="Close item details" onClick={() => requestLeave()} disabled={Boolean(busy)}><X size={19} /></button>
        </div>
        <h2 id={titleId}>{item.title}</h2>
        <div className="editor-panel-actions">
          {status && <span className="editor-status"><span style={{ backgroundColor: status.color }} />{status.name}</span>}
          <button type="button" className="button editor-move-button" onClick={() => onMove(item.id)} disabled={Boolean(busy)}><Workflow size={16} aria-hidden="true" /> Move item</button>
        </div>
      </div>
      <div className="editor-panel-body">
        <nav className="editor-path" aria-label="Item location">
          <span className="editor-path-root"><FolderTree aria-hidden="true" size={15} /> Workspace root</span>
          {path.slice(0, -1).map(({ id, title }) => (
            <span key={id} className="editor-path-ancestor">
              <ChevronRight size={14} aria-hidden="true" />
              <button type="button" onClick={() => requestLeave(id)} disabled={Boolean(busy)}>{title}</button>
            </span>
          ))}
          <span className="editor-path-ancestor" aria-current="page"><ChevronRight size={14} aria-hidden="true" /> {item.title}</span>
        </nav>
        <form className="editor-panel-section" onSubmit={updateItem}>
          <h3>Details</h3>
          <ItemFields value={fields} statuses={state.statuses} members={state.members} onChange={change} disabled={Boolean(busy)} />
          {inlineError('fields')}
          {dirty && (
            <div className="editor-panel-form-actions">
              <button type="button" className="button" onClick={() => { setChanges({}); setError(null); }} disabled={Boolean(busy)}>Discard changes</button>
              <button className="button primary" type="submit" disabled={Boolean(busy)}>{busy === 'fields' ? 'Saving…' : 'Save changes'}</button>
            </div>
          )}
        </form>
        <section className="editor-panel-section">
          <div className="editor-section-heading">
            <h3>Child items <span className="editor-child-count">{children.length}</span></h3>
            <button type="button" className="button editor-add-child" onClick={() => onCreate({ parentId: item.id, kind: childKinds[item.kind] })} disabled={Boolean(busy)}><Plus size={16} aria-hidden="true" /> Add child</button>
          </div>
          {children.length === 0 && <p className="editor-empty">No child items.</p>}
          {children.length > 0 && <ul className="editor-children">
            {children.map(({ id, key, title, kind }) => <li key={id}>
              <button type="button" onClick={() => requestLeave(id)} disabled={Boolean(busy)}>
                <KindIcon kind={kind} /><span className="editor-child-key">{key}</span><span>{title}</span><ChevronRight className="editor-child-arrow" size={16} aria-hidden="true" />
              </button>
            </li>)}
          </ul>}
        </section>
        <section className="editor-panel-section">
          <h3>Comments <span className="editor-child-count">{comments.length}</span></h3>
          <form className="editor-comment-form" onSubmit={addComment}>
            <label className="editor-field">
              <span className="editor-sr-only">Write a comment</span>
              <textarea rows={2} placeholder="Write a comment…" value={comment} maxLength={4000} disabled={Boolean(busy)} onChange={(event) => setComment(event.target.value)} />
            </label>
            {inlineError('comment')}
            <button type="submit" className="button" disabled={Boolean(busy) || !comment.trim()}><MessageSquare aria-hidden="true" size={16} /> {busy === 'comment' ? 'Posting…' : 'Post comment'}</button>
          </form>
          {comments.length > 0 && <ul className="editor-comments">
            {comments.map(({ id, body, createdAt }) => <li key={id}>
              <time dateTime={createdAt}>{formatCommentDate(createdAt)}</time>
              <p>{body}</p>
            </li>)}
          </ul>}
        </section>
        <section className="editor-panel-section editor-delete-section">
          {confirmDelete ? (
            <div className="editor-delete-confirm" role="group" aria-labelledby={deleteTitleId}>
              <h3 id={deleteTitleId}>Delete {item.key}?</h3>
              {descendantCount > 0 && <p>This also deletes {descendantCount} {descendantCount === 1 ? 'descendant' : 'descendants'}.</p>}
              {inlineError('delete')}
              <div className="editor-panel-form-actions">
                <button type="button" className="button" disabled={Boolean(busy)} onClick={() => { setConfirmDelete(false); setError(null); }}>Cancel</button>
                <button type="button" className="button editor-danger-fill" disabled={Boolean(busy)} onClick={deleteItem}>{busy === 'delete' ? 'Deleting…' : 'Confirm delete'}</button>
              </div>
            </div>
          ) : (
            <button type="button" className="button editor-danger" onClick={() => setConfirmDelete(true)} disabled={Boolean(busy)}><Trash2 size={16} aria-hidden="true" /> Delete item</button>
          )}
        </section>
      </div>
    </Overlay>
    {leaveIntent && <DiscardDraftDialog
      onKeepEditing={() => setLeaveIntent(null)}
      onDiscard={() => leaveItem(leaveIntent.nextId)}
    />}
  </>);
}
