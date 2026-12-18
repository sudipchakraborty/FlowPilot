"""! Persistent TLS identity for an explicitly shared FlowPilot workspace."""

import hashlib
import os
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..core.errors import WorkspaceError
from ..core.repository import _acquire_lock, _release_lock


def _publish(path: Path, content: bytes) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _generate(certificate_path: Path, key_path: Path) -> None:
    # Cryptography supplies certificate generation. Python's TLS stack handles the transport.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "FlowPilot Workspace")])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=3650))
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                   .sign(key, hashes.SHA256()))
    _publish(key_path, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    _publish(certificate_path, certificate.public_bytes(serialization.Encoding.PEM))


def load_identity(directory: Path) -> tuple[ssl.SSLContext, str]:
    """! Open or provision the host's TLS certificate and return its SHA-256 fingerprint."""
    certificate_path = directory / "certificate.pem"
    key_path = directory / "private-key.pem"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (directory / "identity.lock").open("a+b") as stream:
            _acquire_lock(stream)
            try:
                if not certificate_path.exists() or not key_path.exists():
                    _generate(certificate_path, key_path)
                context.load_cert_chain(certificate_path, key_path)
                certificate = ssl.PEM_cert_to_DER_cert(certificate_path.read_text(encoding="ascii"))
                return context, hashlib.sha256(certificate).hexdigest()
            finally:
                _release_lock(stream)
    except (ImportError, OSError, ValueError) as error:
        raise WorkspaceError("Could not open the LAN service's TLS identity. Check the desktop installation and workspace permissions.",
                             code="identity_error", status=500) from error
