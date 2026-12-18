"""! Named accounts and offline collaboration adapters for FlowPilot desktop."""

from .accounts import ROLES, Account, AccountStore, authorize, permits
from .client import RemoteWorkspace
from .discovery import DEFAULT_PORT, DISCOVERY_PORT, HostInfo, discover_hosts, local_ipv4_addresses
from .service import LanWorkspaceHost
from .workspace import LocalWorkspace


__all__ = (
    "DEFAULT_PORT", "DISCOVERY_PORT", "ROLES", "Account", "AccountStore", "HostInfo", "LanWorkspaceHost",
    "LocalWorkspace", "RemoteWorkspace", "authorize", "discover_hosts", "local_ipv4_addresses", "permits",
)
