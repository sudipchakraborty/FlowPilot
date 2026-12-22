"""! Immutable, password-free rows for the library administration interface."""

from dataclasses import dataclass

from ..collaboration.accounts import OwnerLink
from ..group_access import AccessGroup, GroupPolicy


@dataclass(frozen=True, slots=True)
class Permission:
    """! One workspace login and its editable access, with an opaque identity for stale checks."""

    login: str
    role: str
    enabled: bool
    protected: bool
    identity: str


@dataclass(frozen=True, slots=True)
class User:
    """! One original account, even if it owns several workspaces."""

    key: OwnerLink
    origin: str
    role: str
    display_name: str
    email: str
    is_superuser: bool
    owned: int


@dataclass(frozen=True, slots=True)
class Project:
    """! A movable project and its total number of items including the project."""

    id: str
    key: str
    title: str
    count: int


@dataclass(frozen=True, slots=True)
class Workspace:
    """! A library entry. The original workspace has the empty string as its key."""

    key: str
    name: str
    owner: OwnerLink | None
    revision: int
    projects: tuple[Project, ...]
    group_grants: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class Directory:
    """! One display snapshot. Mutations must revalidate identities and revisions."""

    users: tuple[User, ...]
    workspaces: tuple[Workspace, ...]
    groups: tuple[AccessGroup, ...] = ()
