"""Atomic JSON file replacement shared by workspace storage and transfer."""

import json
import os
import tempfile
from pathlib import Path
from time import sleep


_REPLACE_RETRY_DELAYS = (0.015, 0.035, 0.075, 0.15, 0.3)
_WINDOWS_SHARING_ERRORS = {5, 32, 33}


def _replace_file(temporary: Path, destination: Path) -> None:
    delays = iter(_REPLACE_RETRY_DELAYS)
    while True:
        try:
            os.replace(temporary, destination)
            return
        except OSError as error:
            if os.name != "nt" or getattr(error, "winerror", None) not in _WINDOWS_SHARING_ERRORS:
                raise
            wait = next(delays, None)
            if wait is None:
                raise
            # Windows can deny a replace while another handle excludes delete sharing.
            sleep(wait)


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        # A committed replacement is readable on filesystems without directory fsync.
        pass


def write_json_atomically(path: Path, document: object) -> None:
    """! Replace a JSON file only after the complete new document is on disk.

    @param path Destination in an existing directory.
    @param document Any JSON-serializable object.
    @throws OSError The document cannot be written to the destination.
    """
    # Encoding in one piece is several times faster than streaming thousands of small chunks.
    text = json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", errors="backslashreplace", newline="\n",
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_file(temporary, path)
        _sync_directory(path.parent)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
