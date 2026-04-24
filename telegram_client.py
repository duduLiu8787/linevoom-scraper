"""Minimal Telegram Bot API client for sendPhoto.

Only what this project needs: upload a local image file with a caption.
Uses the HTTP API directly via requests to avoid pulling in a bot framework.
"""
from __future__ import annotations

import logging
from typing import Optional

import requests

logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendPhoto"
# Telegram caption hard-limit is 1024 characters
CAPTION_LIMIT = 1024


def send_photo(
    token: str,
    chat_id: str,
    photo_path: str,
    caption: Optional[str] = None,
    timeout: int = 60,
) -> bool:
    """Upload a local photo to the Telegram chat.

    Returns True on success, False on any failure. All errors are logged
    so the caller can decide to retry on the next cron tick.
    """
    if not token or not chat_id:
        logger.error("Telegram credentials missing; cannot send photo")
        return False

    url = TELEGRAM_API.format(token=token)
    cap = (caption or "")[:CAPTION_LIMIT]
    data = {"chat_id": chat_id}
    if cap:
        data["caption"] = cap

    try:
        with open(photo_path, "rb") as fh:
            files = {"photo": (photo_path.rsplit("/", 1)[-1], fh, "image/png")}
            resp = requests.post(url, data=data, files=files, timeout=timeout)
    except (OSError, requests.RequestException) as exc:
        logger.error("Telegram sendPhoto transport error: %s", exc)
        return False

    if resp.status_code != 200:
        logger.error(
            "Telegram sendPhoto HTTP %s: %s",
            resp.status_code,
            resp.text[:500],
        )
        return False

    try:
        payload = resp.json()
    except ValueError:
        logger.error("Telegram response not JSON: %s", resp.text[:500])
        return False

    if not payload.get("ok"):
        logger.error("Telegram API returned ok=false: %s", payload)
        return False

    return True
