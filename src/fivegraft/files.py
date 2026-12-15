"""Replace saved files only after their complete new contents are written."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile


@contextmanager
def atomic_path(destination: str | Path, suffix: str = ".tmp") -> Iterator[str]:
    """Yield a temporary path beside destination, replacing destination only on success.

    Close any stream opened on the temporary path before this context exits.
    """
    destination = Path(destination)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{destination.stem}-", suffix=suffix,
                                             dir=destination.parent)
    os.close(descriptor)
    try:
        yield temporary
        os.replace(temporary, destination)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
