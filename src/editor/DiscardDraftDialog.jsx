import { TriangleAlert } from 'lucide-react';
import { useId } from 'react';
import { EditorModalHeader } from './EditorModalHeader.jsx';
import { Overlay } from './Overlay.jsx';

/** Confirms navigation away from an item that has an unsaved draft. */
export function DiscardDraftDialog({ onKeepEditing, onDiscard }) {
  const titleId = useId();
  const descriptionId = useId();

  return (
    <Overlay titleId={titleId} descriptionId={descriptionId} onClose={onKeepEditing}>
      <EditorModalHeader id={titleId} Icon={TriangleAlert} title="Discard unsaved changes?" onClose={onKeepEditing} />
      <div className="editor-modal-body editor-draft-body">
        <p id={descriptionId}>Save your edits or post your comment before leaving this item to keep your work.</p>
      </div>
      <footer className="editor-footer">
        <button type="button" className="button" data-editor-focus="" onClick={onKeepEditing}>Keep editing</button>
        <button type="button" className="button editor-danger-fill" onClick={onDiscard}>Discard draft</button>
      </footer>
    </Overlay>
  );
}
