/** An error whose code and message can be shown to an API caller. */
export class WorkspaceError extends Error {
  constructor(status, code, message) {
    super(message);
    this.name = 'WorkspaceError';
    this.status = status;
    this.code = code;
  }
}

export function invalid(message) {
  return new WorkspaceError(400, 'invalid_input', message);
}

export function missing(message) {
  return new WorkspaceError(404, 'not_found', message);
}
