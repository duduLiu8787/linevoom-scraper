#!/usr/bin/env python3
"""LINE VOOM new-post scraper.

Designed to be run as a one-shot command from cron. For every target user
URL listed in the LINE_VOOM_TARGETS env variable, the script:

  1. Opens the profile page with Playwright (Chromium, headless).
  2. Scrolls to let lazy-loaded posts render.
  3. For each post whose post_id is not yet in data/seen.json:
       - takes an element screenshot,
       - in normal mode: uploads it to Telegram, on success deletes the
         local screenshot and records the post in seen.json,
       - in --debug mode: keeps the screenshot and does NOT touch seen.json
         so the run can be repeated freely.

Usage:
    scraper.py          # normal mode (send to Telegram, persist seen)
    scraper.py --debug  # capture screenshots only, no Telegram, no state

Env vars (loaded from .env in the project directory):
    LINE_VOOM_TARGETS   comma-separated profile URLs
    TELEGRAM_BOT_TOKEN  bot token for sendPhoto
    TELEGRAM_CHAT_ID    destination chat id (user, group, or channel)
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Iterable, List

from dotenv import load_dotenv
from playwright.async_api import async_playwright

from storage import load_seen, mark_sent, now_iso, save_seen
from telegram_client import send_photo
from voom import Post, load_posts, screenshot_post

PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
SCREENSHOT_DIR = DATA_DIR / "screenshots"
SEEN_PATH = DATA_DIR / "seen.json"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def parse_targets(raw: str) -> List[str]:
    """Split and clean the LINE_VOOM_TARGETS env variable."""
    if not raw:
        return []
    items = []
    for part in raw.split(","):
        p = part.strip()
        if p:
            items.append(p)
    return items


def build_caption(post: Post) -> str:
    """Produce the Telegram caption for a delivered post."""
    return (
        f"New LINE VOOM post\n"
        f"post_id: {post.post_id}\n"
        f"profile: {post.target_url}\n"
        f"post: {post.post_url}\n"
        f"captured: {now_iso()}"
    )


async def process_target(
    page,
    target_url: str,
    seen: dict,
    debug: bool,
    token: str,
    chat_id: str,
) -> tuple[int, int, int]:
    """Handle a single target URL.

    Returns a tuple (new_posts, delivered, failed) where `delivered` only
    counts successes in normal mode (debug mode always leaves it at 0).
    """
    posts = await load_posts(page, target_url)
    if not posts:
        return (0, 0, 0)

    new_posts = [p for p in posts if p.post_id not in seen]
    logging.info(
        "target %s: %d total posts, %d new",
        target_url,
        len(posts),
        len(new_posts),
    )

    if not new_posts:
        return (0, 0, 0)

    # Newest-first on the page means oldest-among-new is last; reverse so
    # we deliver the oldest unseen post first and the newest arrives last,
    # matching chronological expectation in Telegram.
    new_posts = list(reversed(new_posts))

    delivered = 0
    failed = 0
    for post in new_posts:
        out_path = SCREENSHOT_DIR / f"{post.post_id}.png"
        ok = await screenshot_post(post, str(out_path))
        if not ok:
            failed += 1
            continue

        if debug:
            logging.info("[debug] screenshot saved: %s", out_path)
            # Debug mode: do not send, do not persist
            continue

        sent = send_photo(
            token=token,
            chat_id=chat_id,
            photo_path=str(out_path),
            caption=build_caption(post),
        )
        if sent:
            delivered += 1
            mark_sent(seen, post.post_id, target_url, first_seen_at=now_iso())
            # Persist after every successful delivery so a crash mid-batch
            # does not cause duplicate re-sends.
            save_seen(str(SEEN_PATH), seen)
            try:
                os.unlink(out_path)
            except OSError as exc:
                logging.warning("could not remove %s: %s", out_path, exc)
        else:
            failed += 1
            logging.warning(
                "delivery failed for %s; screenshot kept at %s for retry",
                post.post_id,
                out_path,
            )

    return (len(new_posts), delivered, failed)


async def run(debug: bool) -> int:
    load_dotenv(PROJECT_DIR / ".env")
    targets = parse_targets(os.getenv("LINE_VOOM_TARGETS", ""))
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if not targets:
        logging.error("LINE_VOOM_TARGETS is empty; nothing to do")
        return 2

    if not debug and (not token or not chat_id):
        logging.error(
            "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing; "
            "run with --debug for screenshot-only mode",
        )
        return 2

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    seen = load_seen(str(SEEN_PATH))
    logging.info(
        "loaded %d seen posts; running %d target(s); debug=%s",
        len(seen),
        len(targets),
        debug,
    )

    total_new = 0
    total_delivered = 0
    total_failed = 0
    had_error = False

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": 1280, "height": 900},
                user_agent=USER_AGENT,
                locale="zh-TW",
            )
            page = await context.new_page()
            for target_url in targets:
                try:
                    n, d, f = await process_target(
                        page,
                        target_url=target_url,
                        seen=seen,
                        debug=debug,
                        token=token,
                        chat_id=chat_id,
                    )
                    total_new += n
                    total_delivered += d
                    total_failed += f
                except Exception as exc:
                    had_error = True
                    logging.exception("error while processing %s: %s", target_url, exc)
        finally:
            await browser.close()

    logging.info(
        "done: new=%d delivered=%d failed=%d",
        total_new,
        total_delivered,
        total_failed,
    )
    if had_error or total_failed:
        return 1
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LINE VOOM scraper (one-shot)")
    parser.add_argument(
        "--debug",
        action="store_true",
        help=(
            "capture element screenshots but do NOT send Telegram and do "
            "NOT update seen.json; screenshots stay in data/screenshots/"
        ),
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="enable DEBUG-level logging",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # Force UTC+8 in log timestamps for consistency with the project convention.
    # `converter` on Formatter is called as `self.converter(secs)`, so it must
    # accept two args when bound to the class; staticmethod prevents binding.
    logging.Formatter.converter = staticmethod(_taipei_converter)

    return asyncio.run(run(debug=args.debug))


def _taipei_converter(secs):
    import time
    # UTC seconds + 8h offset, rendered as struct_time in local-like form
    return time.gmtime(secs + 8 * 3600)


if __name__ == "__main__":
    sys.exit(main())
