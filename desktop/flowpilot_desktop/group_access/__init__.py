"""! Portable group membership and per-resource access decisions. No UI or storage dependencies."""

from dataclasses import dataclass, field
from secrets import token_hex
from unicodedata import normalize


LEVELS = ("view", "read", "write")


@dataclass(frozen=True, slots=True, order=True)
class Principal:
    """! A stable user identity scoped to its issuing directory. Never match by username alone."""

    workspace: str
    username: str
    identity: str


@dataclass(frozen=True, slots=True)
class AccessGroup:
    """! An immutable group, including a membership generation for each user."""

    id: str
    name: str
    members: frozenset[Principal]
    revision: str = ""
    epochs: tuple[tuple[Principal, str], ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class GroupPolicy:
    """! Per-resource group grants. The opaque context binds an editor to the displayed directory."""

    grants: tuple[tuple[str, str], ...] = ()
    revision: str = ""
    context: tuple = field(default=(), repr=False)


def group_name(value: str) -> str:
    """! Normalize names before enforcing uniqueness in the directory."""
    name = normalize("NFC", value.strip()) if isinstance(value, str) else ""
    if not name or not name.isprintable() or len(name) > 80:
        raise ValueError("Enter a group name of 1–80 printable characters.")
    return name


def updated_group(original, name, members):
    """! Retain uninterrupted memberships. Removing and re-adding a member revokes old sessions."""
    members = frozenset(members)
    previous = dict(original.epochs) if original else {}
    epochs = tuple((key, previous.get(key) or token_hex(16)) for key in sorted(members))
    return AccessGroup(original.id if original else token_hex(16), group_name(name), members, token_hex(16), epochs)


def membership_grants(groups, grants):
    """! Return the highest level and contributing membership generations for each principal.

    @param groups Iterable of AccessGroup objects from the trusted directory.
    @param grants Mapping of group IDs to View, Read or Write in lowercase.
    @return Mapping of principal to the effective permission and a stable membership stamp.
    """
    ranked = {}
    stamps = {}
    for group in groups:
        if group.id not in grants:
            continue
        level = LEVELS.index(grants[group.id])
        epochs = dict(group.epochs)
        for member in group.members:
            ranked[member] = max(ranked.get(member, -1), level)
            stamps.setdefault(member, []).append(epochs.get(member, ""))
    return {member: (LEVELS[rank], "".join(sorted(stamps[member]))) for member, rank in ranked.items()}


def effective_permissions(groups, grants):
    """! Describe the same access decision for an administrator's preview."""
    return {member: level for member, (level, _) in membership_grants(groups, grants).items()}
