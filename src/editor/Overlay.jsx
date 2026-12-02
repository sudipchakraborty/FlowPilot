import { useLayoutEffect, useRef } from 'react';
import './editor.css';

/**
 * Displays a native dialog with focus containment, Escape support, and a backdrop.
 * @param {object} props Dialog contents, accessible title ID, and dismissal options.
 */
export function Overlay({ children, titleId, descriptionId, onClose, side = false, dismissOnBackdrop = false, busy = false }) {
  const dialogRef = useRef(null);

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    dialog.showModal();
    dialog.querySelector('[data-editor-focus]')?.focus();
    return () => dialog.close();
  }, []);

  function handleCancel(event) {
    event.preventDefault();
    if (!busy) onClose();
  }

  function handleClick(event) {
    if (busy || !dismissOnBackdrop || event.target !== event.currentTarget) return;
    const { left, right, top, bottom } = event.currentTarget.getBoundingClientRect();
    const { clientX, clientY } = event;
    if (clientX < left || clientX > right || clientY < top || clientY > bottom) onClose();
  }

  return (
    <dialog
      ref={dialogRef}
      className={`editor-overlay ${side ? 'editor-panel' : 'editor-modal'}`}
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      onCancel={handleCancel}
      onClick={handleClick}
    >
      {children}
    </dialog>
  );
}
