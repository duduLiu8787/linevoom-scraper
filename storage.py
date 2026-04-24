"""Seen-post persistence helpers.

Stores a mapping from post_id to metadata describing when a post was first
seen and when it was delivered via Telegram. The file is written only after
a successful delivery so the next run can retry failed deliveries.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone, timedelta
from typing import Dict, Any

TAIPEI_TZ = timezone(timedelta(hours=8))


def now_iso() -> str:
    """Return the current UTC+8 timestamp in ISO-8601 form."""
    return datetime.now(TAIPEI_TZ).replace(microsecond=0).isoformat()


def load_seen(path: str) -> Dict[str, Dict[str, Any]]:
    """Load the seen-post ledger. Returns an empty dict if the file is missing
    or unreadable. A corrupted file is treated as empty rather than raising,
    so a broken file cannot block the scraper; the next successful write will
    overwrite it."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        return data
    except (json.JSONDecodeError, OSError):
        return {}


def save_seen(path: str, data: Dict[str, Dict[str, Any]]) -> None:
    """Atomically persist the seen-post ledger.

    Uses a temp file + rename to avoid corruption if the process is killed
    mid-write.
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    dirname = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".seen_", suffix=".tmp", dir=dirname)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp_path, path)
    except Exception:
        # Clean up the temp file if rename failed
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        raise


def mark_sent(
    data: Dict[str, Dict[str, Any]],
    post_id: str,
    target_url: str,
    first_seen_at: str | None = None,
) -> None:
    """Mutate the ledger dict in-place to record a successfully sent post."""
    ts = now_iso()
    data[post_id] = {
        "target_url": target_url,
        "first_seen_at": first_seen_at or ts,
        "sent_at": ts,
    }
