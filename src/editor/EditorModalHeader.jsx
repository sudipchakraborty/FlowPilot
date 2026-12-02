import { X } from 'lucide-react';

/** Provides a shared title, context, and close action for editor dialogs. */
export function EditorModalHeader({ id, Icon, title, description, onClose, busy = false }) {
  return (
    <header className="editor-modal-header">
      <div className="editor-modal-icon"><Icon aria-hidden="true" size={21} /></div>
      <div className="editor-modal-heading">
        <h2 id={id}>{title}</h2>
        {description && <p>{description}</p>}
      </div>
      <button type="button" className="icon-button editor-close" aria-label="Close dialog" onClick={onClose} disabled={busy}><X size={19} /></button>
    </header>
  );
}
