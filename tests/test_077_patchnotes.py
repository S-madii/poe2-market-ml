"""0.7.7 patch-notes watch tests (source fixed in 0.7.8): listing parsing,
whole-phrase name matching, flag state, and silent failure when the
listings are down or unreadable.

The fake pages are recorded HTML served through httpx.MockTransport,
the same pattern as the updater tests — no real network, no real GGG
page. The real forum listing is newest-first with post titles as
links, so the fake forum listing mirrors that shape. The real forum
and news pages are JavaScript app shells, so a fake shell (no links
at all) mirrors what the plain HTTP client actually gets from them.
"""
import sys
import time
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data.patchnotes import (
    FLAG_VALID_SECONDS,
    FORUM_URL,
    LISTING_URLS,
    NEWS_URL,
    PatchNotesState,
    check_patch_notes,
    extract_text,
    find_patch_notes_link,
    is_app_shell,
    match_item_names,
)

KNOWN = {
    "Chaos Orb": ["chaos"],
    "Exalted Orb": ["exalted"],
    "Divine Orb": ["divine"],
    "Gemcutter's Prism": ["gemcutters"],
    "Uncut Spirit Gem (Level 14)": ["uncut-14"],
    "Uncut Spirit Gem (Level 15)": ["uncut-15"],
    "Mirror of Kalandra": ["mirror"],
}

LISTING = """<html><body><main>
<a href="/news/full-release-live-updates">Path of Exile 2 Full Release - Live Updates</a>
<a href="/news/100c-patch-notes">1.0.0c Patch Notes</a>
<a href="/news/100b-patch-notes">1.0.0b Patch Notes</a>
</main></body></html>"""

# The forum hub, newest first — thread titles link to /community/post/<id>.
FORUM_LISTING = """<html><body><main>
<a href="/community/post/13854">1.0.0c Hotfix 3</a>
<a href="/community/post/13417">1.0.0c Hotfix 2</a>
<a href="/community/post/12865">1.0.0c Patch Notes</a>
</main></body></html>"""

# What the plain HTTP client actually gets from both official pages:
# a JavaScript app shell with no links and no post text.
SHELL = """<!DOCTYPE html><html lang="en"><head><title>Path of Exile 2</title></head>
<body><div id="app"></div><noscript><div>The Path of Exile website
requires JavaScript. Please enable JavaScript or use a different browser</div>
</noscript></body></html>"""

POST_TWO_ITEMS = """<html><body><article>
<h1>1.0.0c Patch Notes</h1>
<p>The Chaos Orb drop rate in endgame maps has been increased, and the
Gemcutter's Prism vendor recipe now costs less. The Chaotic Orb is not
a real item, and neither is gold in this sentence.</p>
</article></body></html>"""

POST_NOTHING_KNOWN = """<html><body><article>
<h1>1.0.0c Patch Notes</h1>
<p>Ten endgame maps are switched back on, troop gold costs are halved,
and the final Act 6 boss fight has been rebalanced.</p>
</article></body></html>"""

POST_SPIRIT_GEM = """<html><body><article>
<h1>1.0.0c Patch Notes</h1>
<p>Uncut Spirit Gem drop rates have been adjusted across all acts.</p>
</article></body></html>"""


def _transport(routes: dict[str, str], seen: list | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url.path))
        body = routes.get(str(request.url.path))
        if body is None:
            return httpx.Response(404, text="not found")
        return httpx.Response(200, text=body)
    return httpx.MockTransport(handler)


class ListingTests(unittest.TestCase):
    def test_newest_patch_notes_link_wins(self) -> None:
        url, title = find_patch_notes_link(LISTING, "https://pathofexile2.com/news")
        self.assertEqual(url, "https://pathofexile2.com/news/100c-patch-notes")
        self.assertEqual(title, "1.0.0c Patch Notes")

    def test_hotfix_posts_count_as_patch_posts(self) -> None:
        html = '<a href="/news/hf5">1.0.0c Hotfix 5</a>'
        url, _title = find_patch_notes_link(html, "https://pathofexile2.com/news")
        self.assertEqual(url, "https://pathofexile2.com/news/hf5")

    def test_no_patch_post_is_none(self) -> None:
        html = '<a href="/news/drops">Twitch Drops</a><a href="/news/faq">FAQ</a>'
        self.assertIsNone(find_patch_notes_link(html, "https://pathofexile2.com/news"))

    def test_extract_text_strips_tags(self) -> None:
        text = extract_text("<h1>Title</h1><p>Chaos Orb <b>drop rate</b></p>")
        self.assertIn("Chaos Orb", text)
        self.assertNotIn("<b>", text)


class MatchingTests(unittest.TestCase):
    def test_whole_phrase_only(self) -> None:
        self.assertEqual(match_item_names("The Chaotic Orb is fake.", ["Chaos Orb"]), [])
        self.assertEqual(match_item_names("the Chaos Orb drop rate", ["Chaos Orb"]), ["Chaos Orb"])

    def test_apostrophe_and_case_do_not_matter(self) -> None:
        self.assertEqual(
            match_item_names("GEMCUTTER'S PRISM vendor recipe", ["Gemcutter's Prism"]),
            ["Gemcutter's Prism"])

    def test_parenthetical_suffix_is_stripped(self) -> None:
        matched = match_item_names("Uncut Spirit Gem drop rates",
                                   ["Uncut Spirit Gem (Level 14)", "Uncut Spirit Gem (Level 15)"])
        self.assertEqual(matched, ["Uncut Spirit Gem (Level 14)", "Uncut Spirit Gem (Level 15)"])

    def test_single_short_words_are_skipped(self) -> None:
        self.assertEqual(match_item_names("gold gold gold", ["Gold"]), [])


class CheckTests(unittest.TestCase):
    def test_forum_listing_flags_items_from_newest_patch_post(self) -> None:
        # Default source is the forum hub, then the news listing.
        self.assertEqual(LISTING_URLS[0], FORUM_URL)
        transport = _transport({"/community/patch-notes": FORUM_LISTING,
                                "/community/post/13854": POST_TWO_ITEMS})
        state, unavailable = check_patch_notes(KNOWN, transport=transport, now=1000.0)
        self.assertFalse(unavailable)
        self.assertIsNotNone(state)
        self.assertEqual(state.post_title, "1.0.0c Hotfix 3")
        self.assertEqual(sorted(state.flagged_item_ids), ["chaos", "gemcutters"])
        self.assertEqual(state.expires_at, 1000.0 + FLAG_VALID_SECONDS)

    def test_forum_shell_falls_back_to_news_listing(self) -> None:
        # The forum is a JavaScript shell the plain client cannot read;
        # a readable news listing still yields its patch post.
        transport = _transport({"/community/patch-notes": SHELL,
                                "/news": LISTING,
                                "/news/100c-patch-notes": POST_TWO_ITEMS})
        state, unavailable = check_patch_notes(KNOWN, transport=transport, now=1000.0)
        self.assertFalse(unavailable)
        self.assertIsNotNone(state)
        self.assertEqual(state.post_title, "1.0.0c Patch Notes")

    def test_post_mentioning_two_known_items_flags_exactly_those_two(self) -> None:
        transport = _transport({"/news": LISTING, "/news/100c-patch-notes": POST_TWO_ITEMS})
        state, unavailable = check_patch_notes(KNOWN, transport=transport, now=1000.0,
                                               news_url="https://pathofexile2.com/news")
        self.assertFalse(unavailable)
        self.assertIsNotNone(state)
        self.assertEqual(state.post_title, "1.0.0c Patch Notes")
        self.assertEqual(sorted(state.flagged_item_ids), ["chaos", "gemcutters"])
        self.assertEqual(state.expires_at, 1000.0 + FLAG_VALID_SECONDS)

    def test_post_mentioning_nothing_known_flags_nothing(self) -> None:
        transport = _transport({"/news": LISTING, "/news/100c-patch-notes": POST_NOTHING_KNOWN})
        state, unavailable = check_patch_notes(KNOWN, transport=transport, now=1000.0,
                                               news_url="https://pathofexile2.com/news")
        self.assertFalse(unavailable)
        self.assertIsNotNone(state)
        self.assertEqual(state.flagged_item_ids, [])

    def test_no_patch_post_returns_none_and_available(self) -> None:
        transport = _transport({"/news": '<a href="/news/drops">Twitch Drops</a>'})
        state, unavailable = check_patch_notes(KNOWN, transport=transport,
                                               news_url="https://pathofexile2.com/news")
        self.assertIsNone(state)
        self.assertFalse(unavailable)

    def test_shell_listings_are_unavailable_and_keep_live_flags(self) -> None:
        # Both official pages are JavaScript shells: nothing could be
        # read, so the live flags survive and the watch reports
        # unavailable instead of claiming no patch notes exist.
        previous = PatchNotesState(post_url="https://pathofexile2.com/community/post/12865",
                                   post_title="1.0.0c Patch Notes",
                                   flagged_item_ids=["chaos"],
                                   seen_at=1000.0, expires_at=1000.0 + FLAG_VALID_SECONDS)
        transport = _transport({"/community/patch-notes": SHELL, "/news": SHELL})
        state, unavailable = check_patch_notes(KNOWN, transport=transport,
                                               previous=previous, now=2000.0)
        self.assertTrue(unavailable)
        self.assertIs(state, previous)
        # With no previous flag there is nothing to keep — still unavailable.
        state, unavailable = check_patch_notes(KNOWN, transport=transport, now=2000.0)
        self.assertTrue(unavailable)
        self.assertIsNone(state)

    def test_unreachable_listings_keep_live_flags(self) -> None:
        # A closed port on localhost: connection refused, no exception
        # escapes, and the live flags survive.
        previous = PatchNotesState(post_url="https://pathofexile2.com/community/post/12865",
                                   post_title="1.0.0c Patch Notes",
                                   flagged_item_ids=["chaos"],
                                   seen_at=1000.0, expires_at=1000.0 + FLAG_VALID_SECONDS)
        state, unavailable = check_patch_notes(
            KNOWN, previous=previous, now=2000.0,
            listing_urls=("http://127.0.0.1:1/forum", "http://127.0.0.1:1/news"))
        self.assertTrue(unavailable)
        self.assertIs(state, previous)

    def test_unreachable_news_page_returns_none_without_raising(self) -> None:
        # A closed port on localhost: connection refused, no exception
        # escapes.
        state, unavailable = check_patch_notes(KNOWN, news_url="http://127.0.0.1:1/news")
        self.assertIsNone(state)
        self.assertTrue(unavailable)

    def test_app_shell_has_no_readable_links(self) -> None:
        self.assertTrue(is_app_shell(SHELL))
        self.assertFalse(is_app_shell(LISTING))
        self.assertFalse(is_app_shell(FORUM_LISTING))

    def test_same_post_is_not_refetched(self) -> None:
        seen: list = []
        transport = _transport({"/news": LISTING, "/news/100c-patch-notes": POST_TWO_ITEMS}, seen)
        previous = PatchNotesState(post_url="https://pathofexile2.com/news/100c-patch-notes",
                                   post_title="1.0.0c Patch Notes",
                                   flagged_item_ids=["chaos"],
                                   seen_at=1000.0, expires_at=1000.0 + FLAG_VALID_SECONDS)
        state, unavailable = check_patch_notes(KNOWN, transport=transport, previous=previous,
                                               now=2000.0,
                                               news_url="https://pathofexile2.com/news")
        self.assertFalse(unavailable)
        self.assertIs(state, previous)
        self.assertEqual(seen, ["/news"])  # listing only; the post was not refetched

    def test_expired_flag_is_replaced_by_the_new_post(self) -> None:
        transport = _transport({"/news": LISTING, "/news/100c-patch-notes": POST_SPIRIT_GEM})
        previous = PatchNotesState(post_url="https://pathofexile2.com/news/100b-patch-notes",
                                   post_title="1.0.0b Patch Notes",
                                   flagged_item_ids=["exalted"],
                                   seen_at=1000.0, expires_at=1000.0 + FLAG_VALID_SECONDS)
        state, unavailable = check_patch_notes(KNOWN, transport=transport, previous=previous,
                                               now=400000.0,
                                               news_url="https://pathofexile2.com/news")
        self.assertFalse(unavailable)
        self.assertIsNotNone(state)
        self.assertEqual(sorted(state.flagged_item_ids), ["uncut-14", "uncut-15"])

    def test_state_round_trips_and_expires(self) -> None:
        state = PatchNotesState(post_url="https://x/y", post_title="T",
                                flagged_item_ids=["a"], seen_at=1000.0,
                                expires_at=1000.0 + FLAG_VALID_SECONDS)
        restored = PatchNotesState.from_dict(state.to_dict())
        self.assertEqual(restored, state)
        self.assertFalse(state.is_expired(now=2000.0))
        self.assertTrue(state.is_expired(now=1000.0 + FLAG_VALID_SECONDS))
        self.assertIsNone(PatchNotesState.from_dict(None))
        self.assertIsNone(PatchNotesState.from_dict({"post_url": ""}))


if __name__ == "__main__":
    unittest.main()
