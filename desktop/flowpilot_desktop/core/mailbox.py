"""! Single-recipient mailbox validation shared by account recovery and notifications."""

from email.errors import HeaderParseError
from email.headerregistry import Address


def mailbox(value: str) -> str:
    """! Return a bare mailbox suitable for a single recipient, or an empty string."""
    if not isinstance(value, str) or len(value) > 320 or any(ord(char) < 32 for char in value):
        return ""
    value = value.strip()
    # Python 3.11's address parser can raise IndexError for a missing domain.
    if not value or value.endswith("@"):
        return ""
    try:
        address = Address(addr_spec=value)
        if address.username and address.domain:
            domain = address.domain.encode("idna").decode("ascii")
            return Address(username=address.username, domain=domain).addr_spec
    # Incomplete domain literals can also trip internal stdlib parser errors.
    except (HeaderParseError, TypeError, ValueError, AttributeError, IndexError):
        pass
    return ""
