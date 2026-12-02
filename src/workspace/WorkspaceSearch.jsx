import { useId, useLayoutEffect, useRef, useState } from 'react';
import { ArrowUpRight, Search, X } from 'lucide-react';
import { parentPath, searchItems } from './model';

/** @brief Search every work item and open results without changing the active view. */
export function WorkspaceSearch({ items, onOpen, onClose }) {
  const [query, setQuery] = useState('');
  const dialog = useRef(null);
  const input = useRef(null);
  const heading = useId();
  const matching = searchItems(items, query);
  const results = matching.slice(0, 12);
  const byId = new Map(items.map((item) => [item.id, item]));

  useLayoutEffect(() => {
    const element = dialog.current;
    if (!element.open) element.showModal();
    input.current.focus();
    return () => element.close();
  }, []);

  function openItem(id) {
    onClose();
    onOpen(id);
  }

  return (
    <dialog ref={dialog} className="search-dialog" aria-labelledby={heading}
      onCancel={onClose} onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="search-inner">
        <h2 id={heading} className="sr-only">Search workspace</h2>
        <form className="search-field" onSubmit={(event) => { event.preventDefault(); if (results.length) openItem(results[0].id); }}>
          <Search size={21} />
          <input ref={input} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search by name, key, or description" aria-label="Search work items" />
          <button type="button" className="icon-button" onClick={onClose} aria-label="Close search"><X size={19} /></button>
        </form>
        <div className="search-results">
          {!query.trim() && <p>Find work items across all projects.</p>}
          {query.trim() && !results.length && <p role="status">No matching work items.</p>}
          {results.map((item) => (
            <button key={item.id} onClick={() => openItem(item.id)} className="search-result">
              <span className="search-key">{item.key}</span>
              <span className="search-result-copy"><strong>{item.title}</strong><small>{parentPath(item, byId) || item.kind}</small></span>
              <ArrowUpRight size={16} aria-hidden="true" />
            </button>
          ))}
          {matching.length > results.length && <p role="status">Showing {results.length} of {matching.length} matches. Refine your search to narrow the results.</p>}
        </div>
      </div>
    </dialog>
  );
}
