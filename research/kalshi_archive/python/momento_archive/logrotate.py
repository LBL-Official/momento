"""Copy-truncate log rotation. launchd keeps its stdout/stderr files open in append mode and never rotates
them, so a rename would leave it writing to the old file. Copy the content aside and truncate in place: the
open append handle then continues at the new end of file. Nothing but our own log files is ever touched,
and archive data (tapes, tables, manifests) is never rotated or deleted.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

DEFAULT_MAX_BYTES = 20 * 1024 * 1024
DEFAULT_KEEP = 3


def rotate_file(path: Path, *, max_bytes: int = DEFAULT_MAX_BYTES, keep: int = DEFAULT_KEEP) -> bool:
    """Rotate ``path`` to ``path.1`` .. ``path.<keep>`` when it exceeds ``max_bytes``. Returns True if rotated."""
    try:
        if path.stat().st_size <= max_bytes:
            return False
    except OSError:
        return False
    for i in range(keep, 1, -1):
        older, newer = path.with_name(f"{path.name}.{i - 1}"), path.with_name(f"{path.name}.{i}")
        if older.exists():
            os.replace(older, newer)
    shutil.copyfile(path, path.with_name(f"{path.name}.1"))
    with open(path, "r+b") as fh:
        fh.truncate(0)
    return True


def rotate_logs(dirs: list[Path], *, max_bytes: int = DEFAULT_MAX_BYTES, keep: int = DEFAULT_KEEP) -> list[str]:
    rotated = []
    for d in dirs:
        for p in sorted(Path(d).glob("*.log")):
            if rotate_file(p, max_bytes=max_bytes, keep=keep):
                rotated.append(str(p))
    return rotated
