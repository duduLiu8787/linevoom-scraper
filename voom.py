"""LINE VOOM page fetcher: loads a target user's VOOM page, scrolls to
trigger lazy-loaded posts, and returns the list of article elements along
with their extracted post IDs.

Design notes:
- Posts live in `<article class="vw_feed_post" id="article_<postId>">`.
- The DOM exposes no per-post hyperlink to the standalone post page, so we
  record the target profile URL as `target_url` and synthesize a best-effort
  canonical post URL for reporting purposes.
- The feed is a lazy list. We load the first batch on page load, then
  attempt to trigger more by scrolling the last article into view and by
  dispatching wheel events. We stop when the count stabilises or a cap is
  reached so a very active account doesn't run the cron job forever.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from typing import List

from playwright.async_api import Page, TimeoutError as PWTimeoutError

logger = logging.getLogger(__name__)

POST_ID_RE = re.compile(r"^article_(\d+)$")
ARTICLE_SELECTOR = "article.vw_feed_post"

# Scroll budget guards: we don't want to chase infinite history on a large
# account, so cap the total scroll rounds and stop early once loading stalls.
MAX_SCROLL_ROUNDS = 20
SCROLL_STALL_TOLERANCE = 2
SCROLL_SETTLE_MS = 1500


@dataclass
class Post:
    post_id: str
    target_url: str
    element_handle: object  # playwright ElementHandle

    @property
    def post_url(self) -> str:
        """Best-effort canonical URL for the single post view."""
        return f"https://linevoom.line.me/post/{self.post_id}"


async def _count_articles(page: Page) -> int:
    return await page.locator(ARTICLE_SELECTOR).count()


async def _scroll_once(page: Page) -> None:
    """Nudge the lazy list to fetch the next batch."""
    # scrollIntoView on the current last article is the most reliable signal
    # to a virtualized/observed list that the user reached the bottom.
    await page.evaluate(
        """
        () => {
          const arts = document.querySelectorAll('article.vw_feed_post');
          if (arts.length) {
            arts[arts.length - 1].scrollIntoView({block: 'end'});
          }
          window.scrollTo(0, document.body.scrollHeight);
        }
        """
    )
    # Also fire wheel events in case the site listens for those specifically.
    try:
        await page.mouse.move(640, 400)
        for _ in range(6):
            await page.mouse.wheel(0, 1200)
    except Exception:  # pragma: no cover - best effort
        pass


async def load_posts(
    page: Page,
    target_url: str,
    max_scrolls: int = MAX_SCROLL_ROUNDS,
) -> List[Post]:
    """Navigate to the target profile and return freshly discovered posts.

    The returned list is in page order (newest first as LINE VOOM renders).
    """
    logger.info("loading %s", target_url)
    await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)

    # networkidle helps the SPA hydrate; swallow timeouts since VOOM keeps
    # connections open for real-time features and may never be fully idle.
    try:
        await page.wait_for_load_state("networkidle", timeout=15000)
    except PWTimeoutError:
        logger.debug("networkidle not reached within timeout; continuing")

    try:
        await page.wait_for_selector(ARTICLE_SELECTOR, timeout=15000)
    except PWTimeoutError:
        logger.warning("no articles appeared on %s", target_url)
        return []

    # Small settle delay to let the initial render finish painting
    await page.wait_for_timeout(1500)

    previous = -1
    stalls = 0
    for i in range(max_scrolls):
        current = await _count_articles(page)
        logger.debug("scroll round %d: %d articles", i, current)
        if current == previous:
            stalls += 1
            if stalls >= SCROLL_STALL_TOLERANCE:
                break
        else:
            stalls = 0
        previous = current
        await _scroll_once(page)
        await page.wait_for_timeout(SCROLL_SETTLE_MS)

    # Collect the articles after scrolling
    handles = await page.locator(ARTICLE_SELECTOR).element_handles()
    posts: List[Post] = []
    for h in handles:
        art_id = await h.get_attribute("id")
        if not art_id:
            continue
        m = POST_ID_RE.match(art_id)
        if not m:
            logger.debug("skipping article with unexpected id=%r", art_id)
            continue
        post_id = m.group(1)
        posts.append(Post(post_id=post_id, target_url=target_url, element_handle=h))

    logger.info("collected %d posts from %s", len(posts), target_url)
    return posts


# JS snippet that fully expands a LINE VOOM post before screenshot.
#
# Long posts are collapsed two ways and we must undo both:
#   1. A `<button class="button_see_more">...顯示更多</button>` toggles the
#      visibility of the long body. Clicking it removes the button from the
#      DOM and sets the `.text_viewer` max-height to `none`.
#   2. As a belt-and-braces fallback (in case VOOM renames the button or the
#      click silently fails), we also force any `.text_viewer` still carrying
#      a `max-height` inline-or-computed cap to render its full scrollHeight.
#
# The function returns a small diagnostic object so the caller can log what it
# did, which is useful when a future redesign breaks our selectors silently.
_EXPAND_JS = """
(article) => {
  const result = {clicked: 0, forced: 0};
  if (!article) return result;
  // Click every see-more button. LINE currently renders one per long post,
  // but be defensive and click all of them; clicking an absent button is
  // a no-op. We intentionally do not use element.click() via Playwright
  // because JS click() avoids needing the element to be in the viewport.
  const btns = article.querySelectorAll('button.button_see_more');
  btns.forEach(b => {
    try { b.click(); result.clicked += 1; } catch (e) {}
  });
  // Fallback: if any .text_viewer is still clamped (scrollHeight exceeds
  // clientHeight or has a non-'none' computed max-height), force it open.
  const viewers = article.querySelectorAll('.text_viewer');
  viewers.forEach(v => {
    const cs = getComputedStyle(v);
    const clamped = (cs.maxHeight && cs.maxHeight !== 'none') ||
                    (v.scrollHeight > v.clientHeight + 2);
    if (clamped) {
      v.style.maxHeight = 'none';
      v.style.overflow = 'visible';
      result.forced += 1;
    }
  });
  return result;
}
"""


async def _expand_post(post: Post) -> None:
    """Expand any 'see more' sections inside a post so the screenshot is full.

    This is best-effort: selector changes on LINE's side must not break the
    whole scraper. We log what happened at debug level and move on.
    """
    try:
        info = await post.element_handle.evaluate(_EXPAND_JS)
        if info and (info.get("clicked") or info.get("forced")):
            logger.debug(
                "expanded %s: clicked=%s forced=%s",
                post.post_id,
                info.get("clicked"),
                info.get("forced"),
            )
    except Exception as exc:  # pragma: no cover - expansion is best effort
        logger.debug("expand failed for %s: %s", post.post_id, exc)


# JS snippet that temporarily hides every position:fixed element on the page
# and returns a token list the caller uses to restore them afterwards.
#
# Why: Playwright's ElementHandle.screenshot() scrolls the element into view
# then clips the viewport. LINE VOOM renders a `<header class="vw_header">`
# with position:fixed/top:0 and z-index:100 that lives in the viewport at all
# times, so after the scroll the fixed header overlaps the top of the article
# and the clip captures that overlap as a white/grey bar covering the author
# name or the first lines of the post body.
#
# We stash each hidden element in a global list keyed by a unique data-attr so
# the restore step can find them again even if the element tree was mutated
# between the two calls (e.g. by the expand step above triggering a reflow).
# We use visibility:hidden instead of display:none to preserve layout, which
# avoids shifting the article's own top coordinate during the screenshot.
_HIDE_FIXED_JS = r"""
() => {
  const marker = '__voomScreenshotHidden';
  const attr = 'data-voom-hidden';
  window[marker] = window[marker] || [];
  const hidden = window[marker];
  const seen = new Set(hidden.map(h => h.el));
  const all = document.querySelectorAll('*');
  let count = 0;
  for (const el of all) {
    if (seen.has(el)) continue;
    const cs = getComputedStyle(el);
    if (cs.position !== 'fixed') continue;
    // Skip already-invisible elements so we don't "restore" them to visible.
    if (cs.visibility === 'hidden' || cs.display === 'none') continue;
    hidden.push({
      el: el,
      prevVisibility: el.style.visibility,
      prevPointerEvents: el.style.pointerEvents,
    });
    el.setAttribute(attr, '1');
    el.style.visibility = 'hidden';
    el.style.pointerEvents = 'none';
    count += 1;
  }
  return count;
}
"""

_RESTORE_FIXED_JS = r"""
() => {
  const marker = '__voomScreenshotHidden';
  const hidden = window[marker] || [];
  let count = 0;
  for (const h of hidden) {
    try {
      h.el.style.visibility = h.prevVisibility || '';
      h.el.style.pointerEvents = h.prevPointerEvents || '';
      h.el.removeAttribute('data-voom-hidden');
      count += 1;
    } catch (e) {}
  }
  window[marker] = [];
  return count;
}
"""


async def _hide_fixed_overlays(page: Page) -> int:
    """Hide all position:fixed elements on the page; returns how many were hidden.

    Used to prevent LINE VOOM's sticky header (header.vw_header, z-index 100)
    from covering the top of the article when taking an element screenshot.
    """
    try:
        return int(await page.evaluate(_HIDE_FIXED_JS) or 0)
    except Exception as exc:  # pragma: no cover - hiding is best effort
        logger.debug("hide fixed overlays failed: %s", exc)
        return 0


async def _restore_fixed_overlays(page: Page) -> int:
    """Undo _hide_fixed_overlays. Safe to call even if nothing was hidden."""
    try:
        return int(await page.evaluate(_RESTORE_FIXED_JS) or 0)
    except Exception as exc:  # pragma: no cover - restore is best effort
        logger.debug("restore fixed overlays failed: %s", exc)
        return 0


async def screenshot_post(post: Post, out_path: str) -> bool:
    """Take an element screenshot of the given post. Returns True on success.

    Pipeline: scroll-into-view -> expand long-text -> hide fixed overlays ->
    element screenshot -> restore overlays. Hiding the fixed header is what
    stops LINE VOOM's sticky top bar from clipping into the captured image
    as a white band covering the author name / first text lines.
    """
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    try:
        # Make sure the element is on screen before screenshotting so lazy
        # images inside it are actually painted.
        await post.element_handle.scroll_into_view_if_needed(timeout=5000)
    except Exception as exc:  # pragma: no cover - scrolling is best effort
        logger.debug("scroll_into_view failed for %s: %s", post.post_id, exc)

    # Expand any collapsed long-text sections before we capture. Must happen
    # after scroll_into_view so the click handler sees a laid-out element,
    # and we sleep briefly for the reflow to settle before screenshotting.
    await _expand_post(post)
    await asyncio.sleep(0.3)

    # Resolve the owning Page from the element handle so we can toggle page-
    # level CSS without threading it through every call site.
    page: Page | None = None
    try:
        frame = await post.element_handle.owner_frame()
        if frame is not None:
            page = frame.page
    except Exception as exc:  # pragma: no cover - owner_frame should always work
        logger.debug("owner_frame failed for %s: %s", post.post_id, exc)

    hidden_count = 0
    if page is not None:
        hidden_count = await _hide_fixed_overlays(page)
        if hidden_count:
            logger.debug("hid %d fixed overlay(s) before screenshot %s",
                         hidden_count, post.post_id)
            # Let the browser reflow after visibility changes so the element
            # screenshot sees a clean layout.
            await page.wait_for_timeout(300)

    ok = True
    try:
        await post.element_handle.screenshot(path=out_path, type="png")
    except Exception as exc:
        logger.error("screenshot failed for %s: %s", post.post_id, exc)
        ok = False
    finally:
        if page is not None and hidden_count:
            restored = await _restore_fixed_overlays(page)
            logger.debug("restored %d overlay(s) after screenshot %s",
                         restored, post.post_id)

    return ok
