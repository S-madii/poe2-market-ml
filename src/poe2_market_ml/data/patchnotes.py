"""Patch-notes watch (0.7.7): flag items GGG names in patch notes, before the patch lands.

How it works: GGG publishes patch notes on the Path of Exile 2 website
(pathofexile2.com/news) before a patch goes live. This module fetches
the news listing, finds the newest post whose title says "patch notes"
or "hotfix", fetches that post, and matches the item names mentioned
in it against the app's known item names. Items named in the notes get
their forecasts marked unreliable until the flag expires — the model
learns from price history, and a patch note is the market being told
the history is about to change.

Honest limits, stated here and in the UI:
  * Patch notes are free text, so matching is approximate. It matches
    a name only as a whole phrase (never a partial word), and it also
    matches the name with a parenthetical suffix stripped ("Uncut
    Spirit Gem (Level 14)" matches a note saying "Uncut Spirit Gem").
    Mentions phrased differently, renamed items, and skills (which are
    not exchange items) are missed.
  * Hotfixes often ship with no notes at all, and notes sometimes
    appear only hours before the patch. The market-shock detection in
    ml_engine.py stays the safety net for everything this misses.
  * The notes rarely state the deploy time in a machine-readable way,
    so the flag clears FLAG_VALID_DAYS after the notes were first
    seen — long enough to cover notes-to-patch plus a day, short
    enough that a stale flag cannot linger. A newer patch-notes post
    replaces the old flags outright.

No Qt here, so tests and the CLI script can use it directly. A failed
check (site down, no post found) returns None and never raises: the
caller keeps the previous flags, and startup and the model are never
affected by a news page being unreachable.
"""
from __future__ import annotations

import html
import logging
import re
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin

log = logging.getLogger("poe2_market_ml.patchnotes")

NEWS_URL = "https://pathofexile2.com/news"
# Notes usually appear hours to two days before the patch; four days
# covers notes-to-patch plus a day of landings, then the flag clears.
FLAG_VALID_DAYS = 4
FLAG_VALID_SECONDS = FLAG_VALID_DAYS * 24 * 3600


@dataclass
class PatchNotesState:
    """The live flag: which post it came from, which items it covers, when it ends."""
    post_url: str = ""
    post_title: str = ""
    flagged_item_ids: list[str] = field(default_factory=list)
    seen_at: float = 0.0
    expires_at: float = 0.0

    def is_expired(self, now: float | None = None) -> bool:
        return (now if now is not None else time.time()) >= self.expires_at

    def to_dict(self) -> dict:
        return {
            "post_url": self.post_url,
            "post_title": self.post_title,
            "flagged_item_ids": list(self.flagged_item_ids),
            "seen_at": self.seen_at,
            "expires_at": self.expires_at,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "PatchNotesState | None":
        if not data or not data.get("post_url"):
            return None
        try:
            return cls(
                post_url=str(data["post_url"]),
                post_title=str(data.get("post_title", "")),
                flagged_item_ids=[str(i) for i in data.get("flagged_item_ids", [])],
                seen_at=float(data.get("seen_at", 0.0)),
                expires_at=float(data.get("expires_at", 0.0)),
            )
        except (TypeError, ValueError):
            return None


class _LinkCollector(HTMLParser):
    """Collects (href, link text) pairs from a page, in document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, "".join(self._text).strip()))
            self._href = None


class _TextExtractor(HTMLParser):
    """Page HTML -> plain text, one line per block of text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if text:
            self.parts.append(text)


def find_patch_notes_link(listing_html: str, base_url: str = NEWS_URL) -> tuple[str, str] | None:
    """Newest patch-notes post in a news listing: (url, title).

    The listing is newest first, so the first link whose text says
    "patch notes" or "hotfix" wins. Links are resolved against the
    listing URL. Returns None when the listing holds no such post.
    """
    collector = _LinkCollector()
    try:
        collector.feed(listing_html)
    except Exception:
        return None
    for href, text in collector.links:
        lowered = text.lower()
        if "patch notes" in lowered or "hotfix" in lowered:
            return urljoin(base_url, href), text
    return None


def extract_text(page_html: str) -> str:
    """Strip tags from a post page, leaving readable plain text."""
    extractor = _TextExtractor()
    try:
        extractor.feed(page_html)
    except Exception:
        return ""
    return html.unescape("\n".join(extractor.parts))


def _normalize(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    return re.sub(r"\s+", " ", text.strip().lower())


def _name_variants(name: str) -> list[str]:
    """A name, plus the name with a parenthetical suffix stripped.

    "Uncut Spirit Gem (Level 14)" is the same item family as a note
    saying "Uncut Spirit Gem" — the suffix is a level variant, not a
    different item.
    """
    variants = [_normalize(name)]
    stripped = re.sub(r"\s*\([^)]*\)\s*$", "", name).strip()
    if stripped and _normalize(stripped) != variants[0]:
        variants.append(_normalize(stripped))
    return variants


def match_item_names(text: str, names: list[str]) -> list[str]:
    """Known item names mentioned in free text, as whole phrases only.

    A name matches when the full phrase (or its parenthetical-stripped
    variant) appears with non-word characters on both sides — "Chaos
    Orb" matches "the Chaos Orb drop rate", never "Chaotic Orb" and
    never a single word inside another word. Single-word names shorter
    than five characters are skipped: they are too generic to trust in
    prose ("Gold" would match every mention of gold). Returns the
    known names that matched, in the order given.
    """
    haystack = _normalize(text)
    matched: list[str] = []
    for name in names:
        for variant in _name_variants(name):
            words = variant.split()
            if len(words) == 1 and len(variant) < 5:
                continue
            if re.search(r"(?<!\w)" + re.escape(variant) + r"(?!\w)", haystack):
                matched.append(name)
                break
    return matched


def check_patch_notes(known_names: dict[str, list[str]], transport=None,
                      previous: PatchNotesState | None = None,
                      now: float | None = None,
                      news_url: str = NEWS_URL) -> PatchNotesState | None:
    """One patch-notes check. Returns the live flag, or None.

    ``known_names`` maps an item name to the item ids it covers (level
    variants share a name). Returns the previous state untouched when
    the newest post is the one already seen and the flag has not
    expired — the post is not refetched. Returns None when the listing
    cannot be fetched, holds no patch-notes post, or the previous flag
    has expired with no new post: the caller clears the flags. A failed
    fetch never raises, so an unreachable news page cannot break
    startup or the model; the previous flags survive a single failed
    fetch because the caller keeps its own copy until a check succeeds.
    """
    from poe2_market_ml.domain.updater import _client_for_url

    now = now if now is not None else time.time()
    try:
        with _client_for_url(news_url, transport) as client:
            resp = client.get(news_url)
            resp.raise_for_status()
            listing_html = resp.text
    except Exception as exc:  # site down, DNS failure, timeout — silent
        log.info("patch-notes check failed (listing unreachable): %s", exc)
        return None
    link = find_patch_notes_link(listing_html, news_url)
    if link is None:
        log.info("patch-notes check: no patch-notes post in the news listing")
        return None
    post_url, post_title = link
    if previous is not None and previous.post_url == post_url and not previous.is_expired(now):
        return previous
    try:
        with _client_for_url(post_url, transport) as client:
            resp = client.get(post_url)
            resp.raise_for_status()
            post_html = resp.text
    except Exception as exc:  # the post itself failed — keep the old flags
        log.info("patch-notes check failed (post unreachable): %s", exc)
        return previous if previous is not None and not previous.is_expired(now) else None
    matched = match_item_names(extract_text(post_html), list(known_names))
    flagged: list[str] = []
    for name in matched:
        flagged.extend(known_names[name])
    state = PatchNotesState(
        post_url=post_url,
        post_title=post_title,
        flagged_item_ids=sorted(set(flagged)),
        seen_at=now,
        expires_at=now + FLAG_VALID_SECONDS,
    )
    log.info("patch-notes check: %r flags %d item(s)", post_title, len(state.flagged_item_ids))
    return state
