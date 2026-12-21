"""Patch-notes watch (0.7.7, source fixed in 0.7.8): flag items GGG names
in patch notes, before the patch lands.

How it works: GGG publishes every patch to the Path of Exile 2 Patch
Notes forum (pathofexile2.com/community/patch-notes) before the patch
goes live. This module fetches that forum listing first, and the news
listing (pathofexile2.com/news) second, finds the newest post whose
title says "patch notes" or "hotfix", fetches that post, and matches
the item names mentioned in it against the app's known item names.
Items named in the notes get their forecasts marked unreliable until
the flag expires — the model learns from price history, and a patch
note is the market being told the history is about to change.

The hard limit, verified 2026-12-21 and stated here, in the UI, and
in the docs: both official pages are JavaScript apps. A plain HTTP
fetch returns a ~7 KB shell ("The Path of Exile website requires
JavaScript") with no links and no post text, so this watch cannot
read either listing and currently flags nothing. The check reports
that as "unavailable" instead of pretending no patch notes exist, and
the diagnostics row says so plainly. The market-shock detection in
ml_engine.py is the working safety net until the forum is readable
again. The old forum on pathofexile.com is readable but dead: its
Patch Notes board was locked on Dec 13, 2026 and its newest GGG note
is the Dec 7 1.0.0 post — no 1.0.0b, 1.0.0c, or hotfixes. The site's
internal API is off limits: robots.txt disallows /api/ and GGG's
developer docs forbid reverse-engineering undocumented endpoints.

Other honest limits:
  * Patch notes are free text, so matching is approximate. It matches
    a name only as a whole phrase (never a partial word), and it also
    matches the name with a parenthetical suffix stripped ("Uncut
    Spirit Gem (Level 14)" matches a note saying "Uncut Spirit Gem").
    Mentions phrased differently, renamed items, and skills (which are
    not exchange items) are missed.
  * Hotfixes often ship with no notes at all, and notes sometimes
    appear only hours before the patch.
  * The notes rarely state the deploy time in a machine-readable way,
    so the flag clears FLAG_VALID_DAYS after the notes were first
    seen — long enough to cover notes-to-patch plus a day, short
    enough that a stale flag cannot linger. A newer patch-notes post
    replaces the old flags outright.

No Qt here, so tests and the CLI script can use it directly. A failed
check (site down, unreadable listings) never raises and never clears
live flags: the caller keeps the previous flags, and startup and the
model are never affected by a page being unreachable.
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

# GGG posts every patch to the Patch Notes forum; the news listing is
# kept as a second source in case a notes post ever appears there.
# Verified 2026-12-21: the forum holds all 19 patches since launch
# (latest 1.0.0c Hotfix 5, Dec 17) and the news listing holds none.
FORUM_URL = "https://pathofexile2.com/community/patch-notes"
NEWS_URL = "https://pathofexile2.com/news"
LISTING_URLS = (FORUM_URL, NEWS_URL)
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


def _collect_links(listing_html: str) -> list[tuple[str, str]]:
    """All (href, link text) pairs on a page, in document order."""
    collector = _LinkCollector()
    try:
        collector.feed(listing_html)
    except Exception:
        return []
    return collector.links


def is_app_shell(listing_html: str) -> bool:
    """True when a listing is a JavaScript app shell, not a readable page.

    Both official pages return a ~7 KB shell with an empty ``<div
    id="app">`` and no links at all — the content only appears after
    JavaScript runs, which this app cannot do. A readable listing
    always has links (navigation, if nothing else), so zero links is
    the tell. Verified live 2026-12-21 on the forum hub, the news
    listing, and a post page.
    """
    return not _collect_links(listing_html)


def find_patch_notes_link(listing_html: str, base_url: str = NEWS_URL) -> tuple[str, str] | None:
    """Newest patch-notes post in a listing: (url, title).

    The listing is newest first, so the first link whose text says
    "patch notes" or "hotfix" wins. Links are resolved against the
    listing URL. Returns None when the listing holds no such post.
    """
    for href, text in _collect_links(listing_html):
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
                      listing_urls: tuple[str, ...] | None = None,
                      news_url: str | None = None) -> tuple[PatchNotesState | None, bool]:
    """One patch-notes check. Returns ``(live flag, unavailable)``.

    ``known_names`` maps an item name to the item ids it covers (level
    variants share a name). Listings are tried in order — the forum
    first, the news listing second — and the first listing holding a
    patch-notes post wins. ``news_url`` is a back-compat single-listing
    override (tests use it); when given, only that listing is checked.

    ``unavailable`` is True when no listing could be read at all
    (fetch failed, or the page is a JavaScript shell with no links):
    the live flags survive — the caller must not clear them — and the
    UI says the watch is unavailable instead of claiming no patch
    notes exist. It is False when at least one listing was readable;
    then ``None`` means the readable listings hold no patch-notes post
    (or the old flag expired), and the caller clears the flags.
    Returns the previous state untouched when the newest post is the
    one already seen and the flag has not expired — the post is not
    refetched. A failed check never raises, so an unreachable page
    cannot break startup or the model.
    """
    from poe2_market_ml.domain.updater import _client_for_url

    if listing_urls is None:
        listing_urls = (news_url,) if news_url is not None else LISTING_URLS
    now = now if now is not None else time.time()
    any_readable = False
    for listing_url in listing_urls:
        try:
            with _client_for_url(listing_url, transport) as client:
                resp = client.get(listing_url)
                resp.raise_for_status()
                listing_html = resp.text
        except Exception as exc:  # site down, DNS failure, timeout — try the next listing
            log.info("patch-notes check failed (listing unreachable): %s", exc)
            continue
        if is_app_shell(listing_html):
            log.info("patch-notes check: %s is a JavaScript page with no readable links",
                     listing_url)
            continue
        any_readable = True
        link = find_patch_notes_link(listing_html, listing_url)
        if link is None:
            log.info("patch-notes check: no patch-notes post in %s", listing_url)
            continue
        post_url, post_title = link
        if previous is not None and previous.post_url == post_url and not previous.is_expired(now):
            return previous, False
        try:
            with _client_for_url(post_url, transport) as client:
                resp = client.get(post_url)
                resp.raise_for_status()
                post_html = resp.text
        except Exception as exc:  # the post itself failed — keep the old flags
            log.info("patch-notes check failed (post unreachable): %s", exc)
            return (previous if previous is not None and not previous.is_expired(now) else None,
                    False)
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
        return state, False
    if not any_readable:
        # Nothing could be read — keep the live flags, report unavailable.
        return (previous if previous is not None and not previous.is_expired(now) else None,
                True)
    return None, False
