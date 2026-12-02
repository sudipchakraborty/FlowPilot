import { useCallback, useEffect, useRef, useState } from 'react';
import { readWorkspace, writeWorkspace } from './api';

/**
 * @brief Loads the workspace and serializes mutations issued by this browser tab.
 * @details The server compares revisions across tabs. A conflict refreshes the snapshot and leaves the user's draft available for retry.
 */
export function useWorkspace() {
  const [state, setState] = useState(null);
  const [loadError, setLoadError] = useState('');
  const latest = useRef(null);
  const queue = useRef(Promise.resolve());

  const accept = useCallback((snapshot) => {
    if (latest.current && snapshot.revision < latest.current.revision) return;
    latest.current = snapshot;
    setState(snapshot);
  }, []);

  const reload = useCallback(async (signal) => {
    setLoadError('');
    try {
      const snapshot = await readWorkspace(signal);
      if (!signal?.aborted) accept(snapshot);
    } catch (error) {
      if (!signal?.aborted) setLoadError(error.message || 'Unable to open the workspace.');
    }
  }, [accept]);

  useEffect(() => {
    const controller = new AbortController();
    void reload(controller.signal);
    return () => controller.abort();
  }, [reload]);

  const dispatch = useCallback((action) => {
    const next = queue.current.then(async () => {
      if (!latest.current) throw new Error('The workspace is still loading.');
      try {
        const snapshot = await writeWorkspace(action, latest.current.revision);
        accept(snapshot);
        return snapshot;
      } catch (error) {
        if (error.status === 409) {
          await reload();
          throw new Error('The workspace changed in another tab. Review the latest data and try again.');
        }
        throw error;
      }
    });
    queue.current = next.catch(() => undefined);
    return next;
  }, [accept, reload]);

  return { state, loadError, reload, dispatch };
}
