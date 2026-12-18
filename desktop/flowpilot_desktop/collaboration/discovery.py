"""! Identify FlowPilot hosts using a small IPv4 LAN broadcast exchange."""

import ipaddress
import json
import re
import secrets
import socket
import threading
from contextlib import ExitStack
from dataclasses import dataclass
from select import select
from time import monotonic


DEFAULT_PORT = 45318
DISCOVERY_PORT = 45319
_QUERY = b"FLOWPILOT:DISCOVER:1:"
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class HostInfo:
    """! A host advertisement. Verify the fingerprint with the host before trusting it."""

    host: str
    port: int
    fingerprint: str
    name: str


def local_ipv4_addresses() -> tuple[str, ...]:
    """! Return available advertised IPv4 addresses and the same-computer address."""
    try:
        discovered = {record[4][0] for record in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        discovered = set()
    addresses = sorted(value for value in discovered if not ipaddress.IPv4Address(value).is_loopback)
    return (*addresses, "127.0.0.1")


class DiscoveryResponder:
    """! Reply to exact FlowPilot discovery queries while the host shares its workspace."""

    def __init__(self, discovery_port: int, service_port: int, fingerprint: str):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("0.0.0.0", discovery_port))
            sock.settimeout(0.25)
        except BaseException:
            sock.close()
            raise
        self._socket = sock
        self._message = json.dumps({"port": service_port, "fingerprint": fingerprint, "name": socket.gethostname()[:80]},
                                   separators=(",", ":"), ensure_ascii=True).encode("ascii")
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="FlowPilot discovery", daemon=True)
        self._thread.start()

    @property
    def port(self) -> int:
        """! Return the bound discovery port."""
        return self._socket.getsockname()[1]

    def _run(self):
        while not self._stop.is_set():
            try:
                message, sender = self._socket.recvfrom(256)
                nonce = message[len(_QUERY):]
                if message.startswith(_QUERY) and re.fullmatch(rb"[0-9a-f]{32}", nonce):
                    self._socket.sendto(nonce + self._message, sender)
            except TimeoutError:
                continue
            except OSError:
                return

    def stop(self):
        """! Close the discovery socket and stop collecting queries."""
        self._stop.set()
        self._thread.join(timeout=1)
        self._socket.close()


def discover_hosts(discovery_port: int = DISCOVERY_PORT, *, timeout: float = 1.0,
                   targets: tuple[str, ...] = ("255.255.255.255", "127.0.0.1")) -> list[HostInfo]:
    """! Broadcast a FlowPilot request across IPv4 adapters and collect replies briefly.

    @param discovery_port UDP port used by FlowPilot discovery responders.
    @param timeout Seconds to collect replies. Invoke on a worker from GUI applications.
    @param targets Addresses to query, including the local computer by default.
    """
    nonce = secrets.token_hex(16).encode("ascii")
    results = {}
    with ExitStack() as stack:
        sockets = []
        for address in local_ipv4_addresses():
            candidate = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            try:
                candidate.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                candidate.bind((address, 0))
                for target in targets:
                    if (address == "127.0.0.1") != (target == "127.0.0.1"):
                        continue
                    candidate.sendto(_QUERY + nonce, (target, discovery_port))
                sockets.append(candidate)
            except OSError:
                continue

        deadline = monotonic() + timeout
        while sockets and (remaining := deadline - monotonic()) > 0:
            ready, _, _ = select(sockets, [], [], remaining)
            for candidate in ready:
                try:
                    data, sender = candidate.recvfrom(1024)
                    if not data.startswith(nonce):
                        continue
                    advertisement = json.loads(data[len(nonce):])
                    port, pin, name = (advertisement[key] for key in ("port", "fingerprint", "name"))
                    if (type(port) is int and 0 < port <= 65535 and isinstance(pin, str) and _FINGERPRINT.fullmatch(pin)
                            and isinstance(name, str) and len(name) <= 80 and name.isprintable()):
                        host = HostInfo(sender[0], port, pin, name)
                        results[(host.host, host.port, host.fingerprint)] = host
                except (OSError, ValueError, KeyError, TypeError):
                    continue
    return sorted(results.values(), key=lambda host: (host.name, host.host, host.port))
