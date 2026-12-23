"""! Bind a downloaded project to its issuing workspace, never to a same-name local user."""

import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from ..collaboration.accounts import credentials_required
from ..core import WorkspaceError
from ..core.json_file import write_json_atomically
from .grants import current_grant


def _save(store, target, records):
    write_json_atomically(store.path, {
        "version": 5, "repository": target[0], "key": target[1], "accounts": records,
    })


def issue_session(store, config, grant, *, creating=False):
    """! Cache only the verified role and a local session stamp after online authentication.

    @param store New staged account file, or a previously provisioned replica.
    @param grant A password-verified grant from the matching repository and workspace key.
    """
    target = config.repository.casefold(), config.key
    with store._locked_data() as data:
        if (store.path.exists() if creating else data.replica != target):
            raise WorkspaceError("This folder already belongs to a different workspace.")
        row = data.records.get(grant.username)
        if not row or row["syncedRevision"] != grant.revision or row["role"] != grant.role:
            row = {"role": grant.role, "stamp": secrets.token_hex(16), "syncedRevision": grant.revision}
            data.records[grant.username] = row
            _save(store, target, data.records)
        return store._session(grant.username, row, row)


def check_session(engine, store, actor):
    """! Check the current GitHub grant before any project transfer, including a queued exit.

    A network failure prevents the transfer. Confirmed revocation also invalidates
    the current window. A later sign-in with a new stamp is never revoked here.
    """
    target = engine.config.repository.casefold(), engine.config.key
    data = store._read()
    if data.replica != target:
        raise WorkspaceError("A synced login cannot be used with another project.")
    store._validated(data, actor)
    row = data.records[actor.username]
    remote = engine.remote.signins()
    head = remote.head()
    grant = None
    if head:
        with TemporaryDirectory() as folder:
            file = Path(folder) / "grants.json"
            remote.fetch(head, file)
            grant = current_grant(file.read_bytes(), *target, actor.username)
    if grant and grant.revision == row["syncedRevision"] and grant.role == row["role"]:
        store.resolve(actor)
        return
    with store._locked_data() as latest:
        if latest.replica == target and latest.records.get(actor.username) == row:
            del latest.records[actor.username]
            _save(store, target, latest.records)
    raise credentials_required()
