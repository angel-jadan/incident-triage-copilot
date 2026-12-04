"""One uploaded alerts file per API key, kept for 24 h (SPEC 5.3).

ponytail: one file per key, no upload history. Replace this module (upload ids, a database)
if the API ever needs history or several uploads per key.
"""
import hashlib
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

from .ingest import read_alerts
from .models import Alert

TTL_SECONDS = 24 * 3600


def digest(key: str) -> str:
    """Session name for a key: the hex digest only, so it can never hold a path separator or the key."""
    return hashlib.sha256(key.encode()).hexdigest()


def path(data_dir, digest_hex: str) -> Path:
    return Path(data_dir) / f"{digest_hex}.jsonl"


def write_temp(data_dir, digest_hex: str, body: bytes, t: float) -> Path:
    """Write an upload next to the sessions (same filesystem, so commit is atomic) with mtime t."""
    temp = Path(data_dir) / f"{digest_hex}.{secrets.token_hex(8)}.tmp"
    try:
        temp.write_bytes(body)
        os.utime(temp, (t, t))
    except BaseException:
        temp.unlink(missing_ok=True)  # a failed write must not leave a file behind
        raise
    return temp


def commit(temp: Path, data_dir, digest_hex: str) -> None:
    os.replace(temp, path(data_dir, digest_hex))


def read(file: Path) -> list[Alert]:
    """Content and upload time come from one open handle, so they always belong to the same upload."""
    with open(file, encoding="utf-8", errors="replace") as f:
        uploaded = datetime.fromtimestamp(os.fstat(f.fileno()).st_mtime, timezone.utc)
        return read_alerts(f, uploaded)


def load(data_dir, digest_hex: str, now: float) -> list[Alert] | None:
    """The session's alerts, or None when there is no file or it is more than 24 h old."""
    try:
        with open(path(data_dir, digest_hex), encoding="utf-8", errors="replace") as f:
            mtime = os.fstat(f.fileno()).st_mtime
            if now - mtime > TTL_SECONDS:
                return None
            return read_alerts(f, datetime.fromtimestamp(mtime, timezone.utc))
    except FileNotFoundError:
        return None
