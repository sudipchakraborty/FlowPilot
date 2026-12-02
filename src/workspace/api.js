/** @file HTTP adapter for the FlowPilot workspace. */

class WorkspaceError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    throw new WorkspaceError(data?.error || 'The workspace server did not respond. Check that it is running.', response.status);
  }
  return data;
}

/** @returns {Promise<object>} The latest workspace snapshot. */
export function readWorkspace(signal) {
  return request('/api/workspace', { signal });
}

/** @returns {Promise<object>} The snapshot after applying an action at the supplied revision. */
export function writeWorkspace(action, expectedRevision) {
  return request('/api/workspace/actions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, expectedRevision }),
  });
}
