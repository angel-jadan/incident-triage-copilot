"""Delete expired session files (SPEC 5.3). Run as `python -m triage.purge`; the purge service loops it."""
import os
import re
import sys
import time
from pathlib import Path

from .sessions import TTL_SECONDS

TEMP_TTL_SECONDS = 3600  # an upload's temporary file this old was left by a crashed upload
# Only names this service writes are ever deleted, so a wrong DATA_DIR cannot lose unrelated files.
_LIMITS = (
    (re.compile("[0-9a-f]{64}[.]jsonl"), TTL_SECONDS),
    (re.compile("[0-9a-f]{64}[.][0-9a-f]{16}[.]tmp"), TEMP_TTL_SECONDS),
)


def _is_expired(p: Path, now: float) -> bool:
    limit = next((seconds for name, seconds in _LIMITS if name.fullmatch(p.name)), None)
    try:
        return limit is not None and p.is_file() and now - p.stat().st_mtime > limit
    except FileNotFoundError:  # already gone
        return False


def expired(data_dir, now: float) -> list[Path]:
    return [p for p in Path(data_dir).iterdir() if _is_expired(p, now)]


def purge(data_dir, now: float | None = None) -> int:
    now = time.time() if now is None else now
    removed = 0
    for p in expired(data_dir, now):
        # Read the modification time again right before deleting: an upload may have replaced the file
        # since it was listed. ponytail: the stat-then-unlink gap is not locked; use a lock file if
        # uploads ever arrive at the very second their session expires.
        if _is_expired(p, now):
            try:
                p.unlink()
                removed += 1
            except (FileNotFoundError, PermissionError):
                pass  # already gone, or open elsewhere (Windows): the next run retries
    return removed


def main() -> int:
    n = purge(os.environ.get("DATA_DIR", "/data"))
    print(f"purge: removed {n} expired file{'' if n == 1 else 's'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
