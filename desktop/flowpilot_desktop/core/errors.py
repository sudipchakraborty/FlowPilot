"""Errors exposed to callers of the workspace core."""


class WorkspaceError(Exception):
    """! An actionable workspace failure with a stable machine-readable code."""

    def __init__(self, message: str, *, code: str = "invalid_input", status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


class RevisionConflict(WorkspaceError):
    """! The requested transaction revision no longer matches the saved workspace."""

    def __init__(self, expected_revision: int, current_revision: int):
        super().__init__(
            "The workspace changed. Refresh it and try again.",
            code="revision_conflict", status=409,
        )
        self.expected_revision = expected_revision
        self.current_revision = current_revision
