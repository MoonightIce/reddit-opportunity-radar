"""The hourly new-word watch: collect, check page one, alert only on openings.

The page-one verdicts are tested against the real pages saved by the first
manual sweep, so the rules have to reproduce the judgments made by hand then.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.new_word_watch import (  # noqa: E402
    _cached_registered,
    as_leads,
    build_kind,
    collect_hf_trending,
    collect_suggest_new,
    collect_x_trends,
    enrich,
    hf_lead_name,
    is_noise,
    seed_batch,
    suggest_score,
    trend_names,
    expand_leads,
    is_tool_query,
    tool_head,
    check,
    collect_steam,
    collect_trends,
    collect_x_labs,
    collect_x_links,
    core_tokens,
    game_name,
    is_named_after,
    link_sites,
    parse_rdap,
    parse_steam,
    rdap_registered,
    run_once,
    site_of,
    summary_markdown,
    trends_newness,
    versioned_names,
)
from src.reddit_radar.trend_api import TrendRateLimited  # noqa: E402

SERP = ROOT / "data" / "raw" / "new-word-hunt-2026-09-29" / "serp"
TODAY = dt.date(2026, 9, 29)
NOW = dt.datetime(2026, 9, 29, 12, 0, tzinfo=dt.timezone.utc)

# Registration dates as RDAP reported them on 2026-09-29; anything else is old.
REGISTERED = {
    "dressmakerwiki.com": "2026-09-22", "dressmakerwiki.site": "2026-09-24",
    "my9games.net": "2026-09-18", "my9games.com": "2026-03-01",
    "songsofglimmerwick.wiki": "2026-09-28", "glimmerwick.wiki": "2026-09-26",
    "songsofglimmerwick.shop": "2026-09-13",
    "klingmotion.com": "2025-12-23", "kling3.io": None,
}


def registered(site):
    if site in REGISTERED:
        return dt.date.fromisoformat(REGISTERED[site]) if REGISTERED[site] else None
    return dt.date(2010, 1, 1)


def saved(name):
    return json.loads((SERP / name).read_text(encoding="utf-8"))


def verdict_for(term, receipt, kind="term"):
    return check({"term": term, "check_query": term, "kind": kind},
                 serp=lambda q: saved(receipt), registered=registered, today=TODAY)


class TermsTest(unittest.TestCase):
    def test_core_tokens_keep_what_names_a_site(self):
        self.assertEqual(core_tokens("kling 4.0"), ["kling"])
        self.assertEqual(core_tokens("hotel lobby ai video"), ["hotel", "lobby"])
        self.assertEqual(core_tokens("songs of glimmerwick"), ["songs", "glimmerwick"])

    def test_short_tokens_count_only_when_nothing_longer_is_left(self):
        self.assertEqual(core_tokens("my 9 games"), ["my", "9"])
        self.assertTrue(is_named_after("my9games.top", "my 9 games"))
        self.assertFalse(is_named_after("9to5mac.com", "my 9 games"))

    def test_one_site_is_the_registrable_domain_or_a_subdomain_on_a_free_host(self):
        self.assertEqual(site_of("www.reddit.com"), "reddit.com")
        self.assertEqual(site_of("dreamina.capcut.com"), "capcut.com")
        self.assertEqual(site_of("news.bbc.co.uk"), "bbc.co.uk")
        self.assertEqual(site_of("nivalisnightswiki.vercel.app"), "nivalisnightswiki.vercel.app")
        self.assertEqual(site_of("pg3d.wiki.gg"), "pg3d.wiki.gg")


class VersionedNamesTest(unittest.TestCase):
    def test_reads_model_names_out_of_translated_posts(self):
        """X shows these posts translated; the names stay in Latin script."""
        self.assertEqual(versioned_names("⚡ 认识 Qwen-Audio-3.1！ASR"), ["Qwen-Audio-3.1"])
        self.assertEqual(versioned_names("Kling 4.0 Flash 现已为 Ultra"), ["Kling 4.0 Flash"])
        self.assertEqual(versioned_names("ElevenLabs v4 现已在 Runway"), ["ElevenLabs v4"])
        self.assertEqual(versioned_names("Opus 4.8都搞不定"), ["Opus 4.8"])

    def test_drops_the_sentence_words_in_front_of_a_name(self):
        self.assertEqual(versioned_names("Meet All-New Kling 4.0!"), ["Kling 4.0"])

    def test_years_counters_quarters_and_prices_are_not_products(self):
        for text in ["Q3 2026 release", "Day 0 support", "Hackathon 2026",
                     "Part 2 of the thread", "COVID-19 update",
                     "ChatGPT Pro 500 plan", "Pro 100 credits"]:
            self.assertEqual(versioned_names(text), [], text)


class TrendsCollectorTest(unittest.TestCase):
    def fake(self, table, calls=None):
        def fetch(seed, geo, time_range):
            if calls is not None:
                calls.append(seed)
            result = table[seed]
            if isinstance(result, Exception):
                raise result
            return result
        return fetch

    @staticmethod
    def row(query, pct=None, breakout=False):
        return {"query": query, "growth": "Breakout" if breakout else f"+{pct}%",
                "breakout": breakout, "growth_pct": None if breakout else pct}

    def test_sport_news_and_weak_growth_are_dropped_and_breakouts_lead(self):
        table = {"ai": [self.row("hotel lobby ai", 3750), self.row("eagles vs bears", 1000),
                        self.row("muse ai", 250), self.row("ai rap video generator", breakout=True)]}
        got, notes = collect_trends(["ai"], fetch=self.fake(table), sleeper=lambda s: None, require_strong=False)
        self.assertEqual([c["term"] for c in got], ["ai rap video generator", "hotel lobby ai"])
        self.assertEqual(notes, [])

    def test_the_first_live_runs_sport_and_fashion_are_noise(self):
        table = {"ai": [self.row(q, 900) for q in [
            "where to watch bears game", "tulip jeans fashion trend fall",
            "dow jones trend", "kane county recorder of deeds ai", "chaturbate recorder ai",
            "siege down detector ai", "hotel lobby ai"]]}
        got, _ = collect_trends(["ai"], fetch=self.fake(table), sleeper=lambda s: None, require_strong=False)
        self.assertEqual([c["term"] for c in got], ["hotel lobby ai"])

    def test_a_browser_failure_on_one_seed_is_noted_and_the_rest_still_read(self):
        """2026-10-09: a tab refusing a CDP command aborted the whole run."""
        class CdpLike(RuntimeError):
            pass
        table = {"generator": CdpLike("Not attached to an active page"),
                 "converter": [self.row("mp4 to mp3 converter", 900)]}
        got, notes = collect_trends(["generator", "converter"], fetch=self.fake(table),
                                    sleeper=lambda s: None, require_strong=False)
        self.assertEqual([c["term"] for c in got], ["mp4 to mp3 converter"])
        self.assertIn("'generator' not read", notes[0])

    def test_under_a_tool_phrase_only_queries_still_asking_for_a_tool_count(self):
        """2026-10-10: `extractor fan`, `japanese ramen simulator` came up under bare roots."""
        table = {"qr code generator": [self.row("qr code generator for threads", breakout=True),
                                       self.row("qr code generator stock", 900),
                                       self.row("free qr code generator with logo", 600)]}
        got, _ = collect_trends(["qr code generator"], fetch=self.fake(table), sleeper=lambda s: None)
        self.assertEqual([c["term"] for c in got],
                         ["qr code generator for threads", "free qr code generator with logo"])
        # The same rule with a play seed would drop every trend name, so it is off there.
        play = {"ai video": [self.row("hotel lobby ai video", 3850)]}
        got, _ = collect_trends(["ai video"], fetch=self.fake(play), sleeper=lambda s: None,
                                require_strong=False)
        self.assertEqual([c["term"] for c in got], ["hotel lobby ai video"])

    def test_quiz_questions_sales_and_long_strings_are_noise(self):
        """All three were Breakouts under `maker` on 2026-10-09."""
        table = {"generator": [
            self.row("victorinox, a company founded in 1884, is the maker of what well known product?",
                     breakout=True),
            self.row("sims 4 generator pack sale", 2050),
            self.row("what is a qr code generator", 900),
            self.row("qr code generator with logo", 900)]}
        got, _ = collect_trends(["generator"], fetch=self.fake(table), sleeper=lambda s: None, require_strong=False)
        self.assertEqual([c["term"] for c in got], ["qr code generator with logo"])

    def test_padding_that_shares_no_word_with_its_seed_is_dropped(self):
        """Seen on the third live run: Breakout filler under `ai video`."""
        table = {"ai video": [self.row("healthy cooking tools", breakout=True),
                              self.row("wellness gadgets", breakout=True),
                              self.row("hotel lobby ai video", 3850)]}
        got, _ = collect_trends(["ai video"], fetch=self.fake(table), sleeper=lambda s: None, require_strong=False)
        self.assertEqual([c["term"] for c in got], ["hotel lobby ai video"])

    def test_a_rate_limit_stops_trends_and_says_how_much_was_not_read(self):
        calls = []
        table = {"ai": [self.row("hotel lobby ai", 3750)], "game": TrendRateLimited("429"),
                 "prompt": [self.row("chatgpt mascot prompt", 4300)]}
        got, notes = collect_trends(["ai", "game", "prompt"], fetch=self.fake(table, calls),
                                    sleeper=lambda s: None, require_strong=False)
        self.assertEqual(calls, ["ai", "game"])
        self.assertEqual([c["term"] for c in got], ["hotel lobby ai"])
        self.assertIn("2 seeds not read", notes[0])


STEAM_HTML = """
<a class="search_result_row"><span class="title">Dressmaker</span>
<div class="search_released responsive_secondrow"> Sep 21, 2026 </div></a>
<a class="search_result_row"><span class="title">PAPERHEAD</span>
<div class="search_released responsive_secondrow"> Oct 10, 2026 </div></a>
<a class="search_result_row"><span class="title">Counter-Strike 2</span>
<div class="search_released responsive_secondrow"> Aug 22, 2012 </div></a>
<a class="search_result_row"><span class="title">Purble Place 3D</span>
<div class="search_released responsive_secondrow"> Q3 2026 </div></a>
"""


class SteamTest(unittest.TestCase):
    def test_parses_titles_and_release_text(self):
        self.assertEqual(parse_steam(STEAM_HTML)[0], ("Dressmaker", "Sep 21, 2026"))

    def test_game_names_are_what_people_type(self):
        self.assertEqual(game_name("ACE COMBAT 8: WINGS OF THEVE"), "ace combat 8")
        self.assertEqual(game_name("DUAL PROTOCOL: The Case of Eva & Miles"),
                         "dual protocol: the case of eva & miles")
        self.assertEqual(game_name("DYNASTY WARRIORS 3: Complete Edition Remastered"),
                         "dynasty warriors 3")
        self.assertEqual(game_name("Total War: SHOGUN 2 - Complete Edition"), "total war: shogun 2")
        self.assertIsNone(game_name("American Truck Simulator - Road Trip: Ford"))
        self.assertIsNone(game_name("Songs of Glimmerwick - Supporter Pack"))

    def test_keeps_games_near_today_and_checks_them_as_wikis(self):
        got, notes = collect_steam(today=TODAY, filters=("popularnew",),
                                   fetcher=lambda url: STEAM_HTML)
        by_term = {c["term"]: c for c in got}
        self.assertEqual(set(by_term), {"dressmaker", "paperhead"})
        self.assertEqual(by_term["paperhead"]["check_query"], "paperhead wiki")
        self.assertEqual(by_term["paperhead"]["kind"], "title")
        self.assertIn("releases 2026-10-10", by_term["paperhead"]["signal"])
        self.assertIn("1 titles without a day-precise date", notes[0])


class XLabsTest(unittest.TestCase):
    def test_only_recent_posts_count_and_one_failed_account_does_not_stop_the_rest(self):
        posts = {"https://x.com/Kling_ai": [
            {"when": "2026-09-28T10:00:00.000Z", "text": "Kling 4.0 将于今年十月发布"},
            {"when": "2026-08-01T10:00:00.000Z", "text": "Kling 3.0 is here"}]}

        def reader(url):
            if url not in posts:
                raise RuntimeError("timeout")
            return posts[url]
        got, notes = collect_x_labs(["Kling_ai", "OpenAI"], reader=reader,
                                    since=NOW - dt.timedelta(hours=48))
        self.assertEqual([c["term"] for c in got], ["kling 4.0"])
        self.assertIn("@OpenAI not read", notes[0])


class XLinksTest(unittest.TestCase):
    def test_pulls_sites_from_text_and_cards_but_not_x_or_video_hosts(self):
        post = {"text": "my 9 games https://my9games.net/en/share/d6e4c",
                "links": ["pic.x.com/abc", "youtube.com/watch?v=1", "来自 my9animes.com"]}
        self.assertEqual(link_sites(post), ["my9games.net", "my9animes.com"])

    def test_only_brand_new_sites_become_candidates(self):
        posts = [{"text": "try my9games.net", "links": []},
                 {"text": "try my9games.net and kapwing.com", "links": []}]
        dates = {"my9games.net": dt.date(2026, 9, 18), "kapwing.com": dt.date(2014, 9, 26)}
        got, notes = collect_x_links(reader=lambda url: posts, registered=dates.get, today=TODAY)
        self.assertEqual([c["term"] for c in got], ["my9games"])
        self.assertIn("in 2 popular post(s)", got[0]["signal"])

    def test_an_unreadable_search_is_a_note_not_an_empty_result(self):
        def reader(url):
            raise RuntimeError("no browser")
        got, notes = collect_x_links(reader=reader, registered=lambda s: None, today=TODAY)
        self.assertEqual(got, [])
        self.assertIn("not read", notes[0])


class RdapTest(unittest.TestCase):
    def test_reads_the_registration_event(self):
        body = {"events": [{"eventAction": "last changed", "eventDate": "2026-09-23T00:00:00Z"},
                           {"eventAction": "registration", "eventDate": "2026-09-22T22:29:21Z"}]}
        self.assertEqual(parse_rdap(body), dt.date(2026, 9, 22))
        self.assertIsNone(parse_rdap({"events": []}))

    def test_a_free_host_subdomain_has_no_registration_to_look_up(self):
        self.assertIsNone(rdap_registered("nivalisnightswiki.vercel.app"))

    def test_lookups_are_cached_in_state(self):
        calls, state = [], {}
        lookup = _cached_registered(state, lambda s: (calls.append(s), dt.date(2026, 9, 1))[1])
        lookup("a.com")
        lookup("a.com")
        self.assertEqual(calls, ["a.com"])
        self.assertEqual(state["rdap"]["a.com"], "2026-09-01")

    def test_a_failed_lookup_is_retried_rather_than_remembered_as_undated(self):
        answers = iter([None, dt.date(2026, 9, 27)])
        state = {}
        lookup = _cached_registered(state, lambda s: next(answers))
        self.assertIsNone(lookup("my9games.top"))
        self.assertEqual(lookup("my9games.top"), dt.date(2026, 9, 27))


class CheckAgainstTheManualSweepTest(unittest.TestCase):
    """Each verdict below is the one reached by hand on 2026-09-29."""

    def test_dressmaker_wiki_is_claimed_by_a_week_old_domain(self):
        got = verdict_for("dressmaker wiki", "dressmaker_wiki.json")
        self.assertEqual(got["verdict"], "claimed")
        self.assertIn("dressmakerwiki.com", [f["site"] for f in got["fresh"]])

    def test_my_9_games_is_claimed(self):
        self.assertEqual(verdict_for("my 9 games", "my_9_games.json")["verdict"], "claimed")

    def test_kling_4_0_is_held_by_the_official_site_older_wrappers_and_aggregators(self):
        got = verdict_for("kling 4.0", "kling_4.0.json")
        self.assertEqual(got["verdict"], "held")
        self.assertIn("klingmotion.com", [s["site"] for s in got["named_old"]])

    def test_hotel_lobby_is_held_by_big_tool_sites(self):
        self.assertEqual(verdict_for("hotel lobby ai video", "hotel_lobby_ai_video.json")["verdict"],
                         "held")

    def test_a_bare_model_name_is_not_a_tool_search(self):
        """On 2026-09-29 `qwen image 2.1` read as open; page one was the maker, the
        model card and press — people looking it up, not for a tool (2026-10-10)."""
        got = verdict_for("qwen image 2.1", "qwen_image_2.1.json")
        self.assertEqual(got["verdict"], "held")
        self.assertIn("not a tool search", got["reason"])

    def test_an_unreleased_game_with_no_fan_site_is_open(self):
        got = verdict_for("paperhead", "paperhead_wiki.json", kind="title")
        self.assertEqual(got["verdict"], "open")

    def test_a_game_with_wiki_domains_registered_this_week_is_claimed(self):
        got = verdict_for("songs of glimmerwick", "songs_of_glimmerwick_wiki.json", kind="title")
        self.assertEqual(got["verdict"], "claimed")
        self.assertEqual({f["site"] for f in got["fresh"]},
                         {"songsofglimmerwick.wiki", "glimmerwick.wiki", "songsofglimmerwick.shop"})

    def test_a_page_one_that_is_mostly_the_makers_own_pages_is_held(self):
        got = verdict_for("elevenlabs v4", "elevenlabs_v4.json")
        self.assertEqual(got["verdict"], "held")
        self.assertIn("elevenlabs.io holds 5 of 7", got["reason"])

    def test_a_game_whose_page_one_is_about_something_else_is_held(self):
        page = {"results": [
            {"position": 1, "host": "www.wikipathways.org", "title": "FSH signaling pathway"},
            {"position": 2, "host": "my.clevelandclinic.org", "title": "Follicle-Stimulating Hormone"}]}
        got = check({"term": "fsh", "check_query": "fsh wiki", "kind": "title", "name": "fsh"},
                    serp=lambda q: page, registered=registered, today=TODAY)
        self.assertEqual(got["verdict"], "held")
        self.assertIn("not about this title", got["reason"])

    def test_a_game_named_by_its_official_site_and_a_game_wiki_is_about_the_game(self):
        """`ace combat 8 wiki` on 2026-09-30: no store page, but plainly the game."""
        page = {"results": [
            {"position": 5, "host": "www.bandainamcoent.com",
             "title": "ACE COMBAT 8: WINGS OF THEVE | Official Site"},
            {"position": 10, "host": "www.pcgamingwiki.com", "title": "Ace Combat 8: Wings of Theve"}]}
        got = check({"term": "ace combat 8: wings of theve", "check_query": "ace combat 8 wiki",
                     "kind": "title", "name": "ace combat 8"},
                    serp=lambda q: page, registered=registered, today=TODAY)
        self.assertEqual(got["verdict"], "open")

    def test_a_big_release_owned_by_guide_sites_is_held(self):
        got = verdict_for("control resonant", "control_resonant_guide.json", kind="title")
        self.assertEqual(got["verdict"], "held")

    def test_a_page_that_cannot_be_read_is_unchecked_never_open(self):
        def broken(query):
            raise RuntimeError("captcha")
        got = check({"term": "x", "check_query": "x", "kind": "term"},
                    serp=broken, registered=registered, today=TODAY)
        self.assertEqual(got["verdict"], "unchecked")


class NewnessTest(unittest.TestCase):
    @staticmethod
    def series(before, recent):
        return [{"value": v} for v in [before] * 69 + recent]

    def test_a_spike_on_a_long_searched_query_is_not_new(self):
        """`snake game google`: +1,300% in a day, searched for a decade."""
        got = trends_newness("snake game google",
                             fetch=lambda *a, **k: self.series(30, [30] * 20 + [100]))
        self.assertIs(got, False)

    def test_a_query_that_did_not_exist_before_is_new(self):
        got = trends_newness("hotel lobby ai video",
                             fetch=lambda *a, **k: self.series(0, [0] * 9 + [40, 80, 100] + [60] * 9))
        self.assertIs(got, True)

    def test_trends_not_read_is_unknown(self):
        def limited(*a, **k):
            raise TrendRateLimited("429")
        self.assertIsNone(trends_newness("x", fetch=limited))


class ToolShapeTest(unittest.TestCase):
    """The target is a tool for a problem, not someone else's proper noun."""

    def test_tool_words_make_a_search_tool_shaped(self):
        for q in ["seedance 2.5 free video generator", "qwen image 2.1 online free",
                  "pdf to word converter", "can i run checker", "how to make hotel lobby ai video"]:
            self.assertTrue(is_tool_query(q), q)
        for q in ["kling 4.0", "ace combat 8", "kling 4.0 release date", "gpt-6 reddit"]:
            self.assertFalse(is_tool_query(q), q)

    def test_a_lead_becomes_the_tool_searches_around_it(self):
        completions = {
            "seedance 2.5 ": ["seedance 2.5 release date", "seedance 2.5 reddit"],
            "seedance 2.5 free": ["seedance 2.5 free", "seedance 2.5 free video generator",
                                  "seedance 2.5 free trial"],
            "seedance 2.5 online": ["seedance 2.5 online", "seedance 2.5 free video generator"],
        }
        lead = {"term": "seedance 2.5", "source": "x-labs", "signal": "@krea_ai 2026-09-29"}
        got, notes = expand_leads([lead], suggest=lambda q: completions.get(q, []))
        terms = [c["term"] for c in got]
        self.assertIn("seedance 2.5 free video generator", terms)
        self.assertNotIn("seedance 2.5 release date", terms)
        self.assertEqual(len(terms), len(set(terms)))
        self.assertTrue(all(c["lead"] == "seedance 2.5" for c in got))
        self.assertIn("→ seedance 2.5", got[0]["signal"])

    def test_as_leads_reports_how_many_names_became_searches(self):
        names = lambda: ([{"term": "kling 4.0", "source": "x-labs", "signal": "@Kling_ai"}], [])  # noqa: E731
        got, notes = as_leads("x-labs", names, suggest=lambda q: ["kling 4.0 free generator"])()
        self.assertEqual([c["term"] for c in got], ["kling 4.0 free generator"])
        self.assertIn("x-labs: 1 name(s) → 1 tool search(es)", notes)

    def test_run_once_drops_collected_terms_without_a_tool_word(self):
        collect = lambda: ([  # noqa: E731
            {"term": "kling 4.0", "check_query": "kling 4.0", "source": "x-labs", "signal": "",
             "kind": "term", "detail": ""},
            {"term": "kling 4.0 free", "check_query": "kling 4.0 free", "source": "x-labs",
             "signal": "", "kind": "term", "detail": ""}], [])
        state = {}
        report = run_once(state=state, now=NOW, collectors=[collect], serp=None,
                          registered=registered)
        self.assertEqual(list(state["terms"]), ["kling 4.0 free"])
        self.assertIn("1 collected term(s) without a tool word dropped", report["notes"])

    def test_backlog_queued_under_older_rules_is_not_checked(self):
        state = {"terms": {
            "ace combat 8: wings of theve": {"term": "ace combat 8: wings of theve", "kind": "title",
                                             "verdict": None, "source": "steam", "sources": ["steam"]},
            "muse spark 1.4": {"term": "muse spark 1.4", "kind": "term", "verdict": None,
                               "source": "x-labs", "sources": ["x-labs"]}}}
        report = run_once(state=state, now=NOW, collectors=[], serp=lambda q: saved("qwen_image_2.1.json"),
                          registered=registered)
        self.assertEqual(report["checks"], [])

    def test_stored_terms_the_current_rules_reject_are_not_listed(self):
        quiz = "victorinox, a company founded in 1884, is the maker of what well known product?"
        state = {"terms": {quiz: {"term": quiz, "kind": "term", "verdict": "open", "source": "trends",
                                  "sources": ["trends"], "signal": "", "first_seen": "2026-10-09T07:32:00+00:00",
                                  "page_one": {}}}}
        text = summary_markdown(state, {"at": "x", "collected": 0, "new_terms": [], "checks": [],
                                        "alerts": [], "claimed_since_open": [], "notes": []})
        self.assertNotIn("victorinox", text)

    def test_the_tool_category_borrows_a_cpc_a_new_term_lacks(self):
        self.assertEqual(tool_head("seedance 2.5 free video generator", "seedance 2.5"),
                         "ai video generator")
        self.assertIsNone(tool_head("qwen image 2.1 online free", "qwen-image-2.1"))
        self.assertEqual(tool_head("pdf to word converter free", None), "pdf word converter")


class BuildKindTest(unittest.TestCase):
    """Whether a newcomer can ship it as a static page, from words seen in 2026-09/10."""

    def test_static_page_tools(self):
        for term in ["cs2 crosshair code converter", "risk of rain 2 save editor", "my9albums template",
                     "qr code generator with logo", "roth conversion calculator", "react online compiler",
                     "chatgpt mascot prompt"]:
            self.assertEqual(build_kind(term), "frontend", term)

    def test_tools_that_need_a_server_or_a_model(self):
        for term in ["burning bridges ai video generator", "wattpad downloader", "bfs best face swap video",
                     "seedance 2.5 free video generator", "gpt image 2.5 api", "anime portrait maker"]:
            self.assertEqual(build_kind(term), "backend", term)

    def test_front_end_terms_are_checked_first_within_a_source(self):
        collect = lambda: ([  # noqa: E731
            {"term": "burning bridges ai video generator", "check_query": "a", "source": "trends",
             "signal": "", "kind": "term", "detail": ""},
            {"term": "cs2 crosshair code converter", "check_query": "b", "source": "trends",
             "signal": "", "kind": "term", "detail": ""}], [])
        report = run_once(state={}, now=NOW, collectors=[collect], serp=lambda q: saved("qwen_image_2.1.json"),
                          registered=registered, max_checks=1)
        self.assertEqual(report["checks"][0]["term"], "cs2 crosshair code converter")


class VerdictOrderTest(unittest.TestCase):
    """Established sites are the wall; new sites on a new word are expected."""

    @staticmethod
    def page(hosts):
        return {"results": [{"position": i + 1, "host": h, "title": h} for i, h in enumerate(hosts)]}

    def test_established_sites_hold_a_page_even_with_new_sites_on_it(self):
        page = self.page(["newtool.app", "capcut.com", "kapwing.com", "media.io", "lightxeditor.com"])
        got = check({"term": "hotel lobby ai template", "check_query": "x", "kind": "term"},
                    serp=lambda q: page,
                    registered=lambda s: TODAY - dt.timedelta(days=3) if s == "newtool.app" else dt.date(2015, 1, 1),
                    today=TODAY)
        self.assertEqual(got["verdict"], "held")

    def test_a_few_new_sites_is_claimed_and_more_than_five_is_crowded(self):
        few = self.page(["a1.app", "a2.app", "reddit.com"])
        many = self.page([f"a{i}.app" for i in range(6)])
        fresh = lambda s: TODAY - dt.timedelta(days=2)  # noqa: E731
        cand = {"term": "x generator", "check_query": "x", "kind": "term"}
        self.assertEqual(check(cand, serp=lambda q: few, registered=fresh, today=TODAY)["verdict"], "claimed")
        crowded = check(cand, serp=lambda q: many, registered=fresh, today=TODAY)
        self.assertEqual(crowded["verdict"], "held")
        self.assertIn("crowded: 6 new sites", crowded["reason"])


class ToolSearchTest(unittest.TestCase):
    """What is wanted is a search for a tool on a website (the user, 2026-10-10)."""

    @staticmethod
    def page(rows):
        return {"results": [{"position": i + 1, "host": h, "title": title} for i, (h, title) in enumerate(rows)]}

    def verdict(self, term, rows):
        return check({"term": term, "check_query": term, "kind": "term"}, serp=lambda q: self.page(rows),
                     registered=lambda s: dt.date(2012, 1, 1), today=TODAY)

    def test_an_event_tracker_is_information_not_a_tool(self):
        got = self.verdict("moab 240 tracker", [
            ("www.moab240.com", "Moab 240 Endurance Run"), ("www.reddit.com", "Moab 240 live"),
            ("www.runnersworld.com", "Moab 240 results and leaders")])
        self.assertEqual(got["verdict"], "held")
        self.assertIn("not a tool search", got["reason"])

    def test_a_search_naming_the_provider_of_the_tool_is_theirs(self):
        got = self.verdict("rotowire cfb optimizer", [
            ("www.rotowire.com", "College Football DFS Lineup Optimizer"), ("www.reddit.com", "rotowire")])
        self.assertEqual(got["verdict"], "held")
        self.assertIn("names rotowire.com", got["reason"])

    def test_a_competitor_on_a_free_host_is_not_the_brand_named_in_the_search(self):
        """2026-10-10: `rain` matched rain-shift.vercel.app, a fellow save-editor site."""
        got = self.verdict("risk of rain 2 save editor", [
            ("rain-shift.vercel.app", "Risk of Rain 2 Save Editor"), ("www.reddit.com", "save editor?"),
            ("riskofrain2.wiki.gg", "Risk of Rain 2 Wiki")])
        self.assertNotIn("names", got.get("reason", ""))

    def test_an_ordinary_tool_word_is_not_a_brand(self):
        """2026-10-10: `font generator numbers` was read as naming fontgen.cool."""
        got = self.verdict("font generator numbers", [
            ("fontgen.cool", "Font Generator - Fancy Text"), ("www.reddit.com", "font generator"),
            ("lingojam.com", "Number Font Generator")])
        self.assertNotIn("names", got.get("reason", ""))
        got = self.verdict("quetext plagiarism checker", [("www.quetext.com", "Plagiarism Checker | Quetext")])
        self.assertIn("names quetext.com", got["reason"])

    def test_appliances_are_not_tools(self):
        self.assertTrue(is_noise("keurig smart coffee maker data traffic"))

    def test_a_strong_tool_word_needs_no_tool_page_to_count(self):
        got = self.verdict("cs2 crosshair code converter", [
            ("www.reddit.com", "I built a tool to convert your old crosshair code"),
            ("www.youtube.com", "new crosshair codes"), ("csgo-news.example", "CS2 update notes")])
        self.assertEqual(got["verdict"], "open")

    def test_a_platform_named_in_the_search_but_not_offering_the_tool_does_not_hold_it(self):
        got = self.verdict("wattpad downloader", [
            ("www.wattpad.com", "Wattpad - Where stories live"), ("www.reddit.com", "wattpad download"),
            ("old-tool.example", "Wattpad Downloader Online")])
        self.assertNotIn("names", got.get("reason", ""))

    def test_live_trackers_need_a_backend(self):
        self.assertEqual(build_kind("isaias live tracker"), "backend")

    def test_old_terms_from_trends_skip_the_page_one_read(self):
        reads = []
        collect = lambda: ([{"term": "snake game google online", "check_query": "q", "source": "trends",  # noqa: E731
                             "signal": "", "kind": "term", "detail": ""}], [])
        run_once(state={}, now=NOW, collectors=[collect],
                 serp=lambda q: (reads.append(q), saved("qwen_image_2.1.json"))[1],
                 registered=registered, newness=lambda t: False)
        self.assertEqual(reads, [])


class SuggestNewTest(unittest.TestCase):
    def test_the_first_read_is_a_baseline_and_later_new_completions_are_candidates(self):
        state = {}
        day1 = {"qr code generator": ["qr code generator free", "qr code generator with logo"]}
        got, notes = collect_suggest_new(state, ["qr code generator"],
                                         suggest=lambda q: day1["qr code generator"])
        self.assertEqual(got, [])
        self.assertIn("baseline only", notes[-1])
        day2 = ["qr code generator free", "qr code generator for threads", "qr code generator stock"]
        got, _ = collect_suggest_new(state, ["qr code generator"], suggest=lambda q: day2)
        self.assertEqual([c["term"] for c in got], ["qr code generator for threads"])
        self.assertEqual((got[0]["source"], got[0]["score"]), ("suggest", 2))
        got, _ = collect_suggest_new(state, ["qr code generator"], suggest=lambda q: day2)
        self.assertEqual(got, [])

    def test_scores_new_word_over_new_combination_over_modifiers(self):
        """From the 2026-10-10 run: 25 first-seen completions, nearly all rotation."""
        known = {"image", "to", "video", "ai", "generator", "free", "yen", "usd"}
        self.assertEqual(suggest_score("qr code generator for threads", "qr code generator", known)[0], 2)
        self.assertEqual(suggest_score("image to video ai generator free", "image to video", known)[0], 1)
        self.assertEqual(suggest_score("currency converter yen to usd", "currency converter", known)[0], 0)
        self.assertEqual(suggest_score("pdf to word converter free online", "pdf to word", known)[0], 0)
        self.assertEqual(suggest_score("calendar template july 2026", "calendar template", known)[0], 0)

    def test_modifier_only_completions_wait_for_a_second_sighting(self):
        state = {"suggest_seen": {"age calculator": ["age calculator free"]}}
        seen_twice = ["age calculator free", "age calculator by year"]
        got, notes = collect_suggest_new(state, ["age calculator"], suggest=lambda q: seen_twice)
        self.assertEqual(got, [])
        self.assertIn("held back", notes[-1])
        got, _ = collect_suggest_new(state, ["age calculator"], suggest=lambda q: seen_twice)
        self.assertEqual([c["term"] for c in got], ["age calculator by year"])
        self.assertIn("seen 2×", got[0]["signal"])

    def test_a_new_word_is_checked_before_a_new_combination(self):
        state = {"suggest_seen": {"image to video": ["image to video free"],
                                  "qr code generator": ["qr code generator free"]}}
        comps = {"image to video": ["image to video ai generator free"],
                 "qr code generator": ["qr code generator for threads"]}
        collect = lambda: collect_suggest_new(state, ["image to video", "qr code generator"],  # noqa: E731
                                              suggest=lambda q: comps[q.strip()])
        report = run_once(state=state, now=NOW, collectors=[collect],
                          serp=lambda q: saved("qwen_image_2.1.json"), registered=registered, max_checks=1)
        self.assertEqual(report["checks"][0]["term"], "qr code generator for threads")


class NewSourcesTest(unittest.TestCase):
    def test_seeds_rotate_so_every_seed_is_read_across_runs(self):
        state, seeds = {}, [f"s{i}" for i in range(10)]
        runs = [seed_batch(state, seeds, 4) for _ in range(3)]
        self.assertEqual(runs[0], ["s0", "s1", "s2", "s3"])
        self.assertEqual(runs[2], ["s8", "s9", "s0", "s1"])

    def test_hf_repo_names_lose_their_packaging(self):
        self.assertEqual(hf_lead_name("Lightricks/LTX-2.5"), "ltx 2.5")
        self.assertEqual(hf_lead_name("autotrust/JEV-27B-VL"), "jev vl")
        self.assertEqual(hf_lead_name("Viggle/Qwen-Image-2.1-viggle-turbo"), "qwen image 2.1 viggle")

    def test_hf_keeps_new_consumer_models_and_spaces_only(self):
        rows = {
            "models": [
                {"id": "Lightricks/LTX-2.5", "createdAt": "2026-09-20T00:00:00Z", "pipeline_tag": "image-to-video"},
                {"id": "Aleph-Alpha/Kolibri-1", "createdAt": "2026-10-02T00:00:00Z", "pipeline_tag": "text-generation"},
                {"id": "x/Qwen-Image-2.1-Uncensored-GGUF", "createdAt": "2026-09-20T00:00:00Z", "pipeline_tag": "text-to-image"},
                {"id": "old/Flux-1", "createdAt": "2025-01-01T00:00:00Z", "pipeline_tag": "text-to-image"}],
            "spaces": [{"id": "hugging-apps/bfs-best-face-swap", "createdAt": "2026-09-27T00:00:00Z", "sdk": "gradio"}],
        }
        got, notes = collect_hf_trending(today=TODAY, fetcher=lambda url: rows["models" if "/models" in url else "spaces"])
        self.assertEqual(sorted(c["term"] for c in got), ["bfs best face swap", "ltx 2.5"])
        self.assertEqual(notes, [])

    def test_trend_names_come_from_several_posts_in_any_language(self):
        posts = [
            {"text": "Quavo 和 Takeoff 的《Hotel Lobby》再次席卷社交媒体，这要归功于一个病毒式 AI 趋势"},
            {"text": "How to make the Hotel Lobby AI video in CapCut #HotelLobbyTrend"},
            {"text": "Tried the #HotelLobby trend today"},
            {"text": "Only one post mentions Banana Split"},
        ]
        names = dict(trend_names(posts))
        self.assertEqual(names.get("hotel lobby"), 3)
        self.assertNotIn("banana split", names)
        self.assertNotIn("capcut", names)

    def test_an_ordinary_word_model_name_keeps_only_media_completions(self):
        """`prism` is an image-to-video model; Google completes it to GraphPad."""
        lead = {"term": "prism", "source": "hf", "signal": "HF model FrancisRing/Prism",
                "pipeline": "image-to-video"}
        completions = ["prism free trial graphpad", "prism free download", "prism ai video generator",
                       "prism image to video free", "prismatic free online", "prisma ai generator",
                       "prism template printable"]
        got, _ = expand_leads([lead], suggest=lambda q: completions)
        self.assertEqual(sorted(c["term"] for c in got),
                         ["prism ai video generator", "prism image to video free"])

    def test_developer_searches_and_one_word_space_names_are_dropped(self):
        leads = [{"term": "bfs best face swap", "source": "hf", "signal": "HF space", "pipeline": None},
                 {"term": "browser", "source": "hf", "signal": "HF space", "pipeline": None}]
        completions = {"bfs best face swap": ["bfs best face swap github", "bfs best face swap comfyui",
                                              "bfs best face swap video online"],
                       "browser": ["browser free video editor", "browser template"]}
        got, _ = expand_leads(leads, suggest=lambda q: next(
            v for k, v in completions.items() if q.startswith(k)))
        self.assertEqual([c["term"] for c in got], ["bfs best face swap video online"])

    def test_a_sentence_start_is_not_a_trend_name(self):
        posts = [{"text": "Meanwhile, Punjab is busy."}, {"text": "Meanwhile the Punjab news."},
                 {"text": "the same post twice"}, {"text": "the same post twice"}]
        self.assertEqual(trend_names(posts), [])

    def test_trend_posts_are_kept_for_a_person_to_read(self):
        sink = []
        posts = [{"when": "2026-10-08T10:00:00Z", "text": "日本的新AI趋势将一张照片变成病毒式短片"},
                 {"when": "2026-10-08T10:00:00Z", "text": "日本的新AI趋势将一张照片变成病毒式短片"}]
        collect_x_trends(reader=lambda url: posts, today=TODAY, queries=("q",), sink=sink)
        self.assertEqual(len(sink), 1)
        self.assertIn("日本的新AI趋势", sink[0]["text"])

    def test_quoted_names_in_original_posts_are_trend_names(self):
        posts = [{"text": "Everyone is doing the 'Burning Bridges' AI edit right now"},
                 {"text": "How I made the \u201cBurning Bridges\u201d video with Higgsfield"}]
        self.assertEqual(dict(trend_names(posts)).get("burning bridges"), 2)

    def test_trend_leads_drop_developer_searches_too(self):
        lead = {"term": "minimax h3", "source": "x-trends", "signal": "named in 2 trend post(s)"}
        completions = ["minimax h3 free huggingface", "minimax h3 how to use lora",
                       "minimax h3 ai video generator"]
        got, _ = expand_leads([lead], suggest=lambda q: completions)
        self.assertEqual([c["term"] for c in got], ["minimax h3 ai video generator"])

    def test_curator_timelines_count_only_recent_posts(self):
        timeline = [{"when": "2026-09-28T10:00:00Z", "text": "old post"},
                    {"when": "2026-09-27T10:00:00Z", "text": "older post"},
                    {"when": "2026-09-01T10:00:00Z", "text": "pinned post from last month"}]
        sink = []
        collect_x_trends(reader=lambda url: timeline if "/search" not in url else [],
                         today=TODAY, curators=("minchoi",), queries=(), sink=sink)
        self.assertEqual(sorted(p["text"] for p in sink), ["old post", "older post"])

    def test_x_trend_searches_that_fail_are_noted(self):
        def reader(url):
            raise RuntimeError("no browser")
        got, notes = collect_x_trends(reader=reader, today=TODAY)
        self.assertEqual(got, [])
        self.assertTrue(any("not read" in n for n in notes))


class EnrichTest(unittest.TestCase):
    def state(self):
        return {"terms": {"seedance 2.5 free video generator": {
            "term": "seedance 2.5 free video generator", "lead": "seedance 2.5",
            "source": "x-labs", "sources": ["x-labs"], "signal": "@krea_ai", "verdict": "open",
            "first_seen": "2026-10-09T00:00:00+00:00",
            "page_one": {"verdict": "open", "fresh": [], "named_old": [], "established": [],
                         "discussion": 3}}}}

    def test_size_is_the_ratio_to_the_anchor_times_its_volume(self):
        state = self.state()
        notes = enrich(state, ["seedance 2.5 free video generator"],
                       compare=lambda ts: {ts[0]: {"mean": 50.0, "recent": 50.0},
                                           ts[1]: {"mean": 5.0, "recent": 10.0}},
                       volumes=lambda kws: {"ai video generator": {"search_volume": 450000, "cpc": 2.4}},
                       anchor=("higgsfield", 246_000))
        rec = state["terms"]["seedance 2.5 free video generator"]
        # The category has Ads volume, so it is the anchor: 5/50 × 450,000.
        self.assertEqual(rec["size_anchor"], "ai video generator")
        self.assertEqual(rec["size_estimate"], 45_000)
        self.assertEqual(rec["size_recent"], 90_000)
        self.assertIsNone(rec["volume"])
        self.assertEqual((rec["head"], rec["head_cpc"]), ("ai video generator", 2.4))
        self.assertEqual(notes, [])

    def test_without_category_volume_the_fixed_anchor_is_used(self):
        state = self.state()
        seen = []
        enrich(state, ["seedance 2.5 free video generator"],
               compare=lambda ts: (seen.append(ts), {ts[0]: {"mean": 50.0, "recent": 50.0},
                                                     ts[1]: {"mean": 5.0, "recent": 5.0}})[1],
               volumes=None, anchor=("higgsfield", 246_000))
        self.assertEqual(seen[0][0], "higgsfield")
        self.assertEqual(state["terms"]["seedance 2.5 free video generator"]["size_estimate"], 24_600)

    def test_a_term_too_small_for_the_scale_is_below_one_point_not_a_number(self):
        """`gpt-6 free` against higgsfield read ~80 on 2026-10-09: a rounding artefact."""
        state = self.state()
        enrich(state, ["seedance 2.5 free video generator"],
               compare=lambda ts: {ts[0]: {"mean": 50.0, "recent": 50.0}, ts[1]: {"mean": 0.02, "recent": 0}},
               volumes=None, anchor=("higgsfield", 246_000))
        rec = state["terms"]["seedance 2.5 free video generator"]
        self.assertIsNone(rec["size_estimate"])
        self.assertEqual(rec["size_below"], 4_920)

    def test_a_keyword_too_long_for_google_ads_is_not_sent(self):
        state = self.state()
        long_term = "victorinox company founded in 1884 is the maker of what well known product"
        state["terms"][long_term] = {"term": long_term, "lead": None}
        sent = []
        enrich(state, ["seedance 2.5 free video generator", long_term], compare=None,
               volumes=lambda kws: (sent.extend(kws), {})[1])
        self.assertNotIn(long_term, sent)
        self.assertIn("seedance 2.5 free video generator", sent)

    def test_a_size_not_read_is_unknown_and_noted(self):
        state = self.state()

        def limited(terms):
            raise TrendRateLimited("429")
        notes = enrich(state, ["seedance 2.5 free video generator"], compare=limited, volumes=None)
        self.assertNotIn("size_estimate", state["terms"]["seedance 2.5 free video generator"])
        self.assertIn("not read", notes[0])

    def test_the_table_row_shows_size_and_the_borrowed_cpc(self):
        state = self.state()
        enrich(state, ["seedance 2.5 free video generator"],
               compare=lambda ts: {ts[0]: {"mean": 50.0, "recent": 50.0}, ts[1]: {"mean": 5.0, "recent": 5.0}},
               volumes=lambda kws: {"ai video generator": {"search_volume": 450000, "cpc": 2.4}})
        text = summary_markdown(state, {"at": "2026-10-09T00:00:00+00:00", "collected": 1,
                                        "new_terms": [], "notes": [], "claimed_since_open": [],
                                        "checks": [{"term": "seedance 2.5 free video generator",
                                                    "verdict": "open"}]})
        self.assertIn("~45,000", text)
        self.assertIn("对比 ai video generator", text)
        self.assertIn("ai video generator: $2.40", text)


class RunOnceTest(unittest.TestCase):
    def setUp(self):
        self.pages = {"qwen image 2.1 online free": "qwen_image_2.1.json", "dressmaker wiki": "dressmaker_wiki.json"}
        self.collect = lambda: ([
            {"term": "qwen image 2.1 online free", "check_query": "qwen image 2.1 online free", "source": "x-labs",
             "signal": "@Alibaba_Qwen 2026-09-21", "kind": "term", "detail": ""},
            {"term": "dressmaker", "check_query": "dressmaker wiki", "source": "steam",
             "signal": "released 2026-09-21", "kind": "title", "detail": ""}], [])

    def serp(self, query):
        return saved(self.pages[query])

    def run_at(self, state, now, serp="default", **kw):
        return run_once(state=state, now=now, collectors=[self.collect],
                        serp=self.serp if serp == "default" else serp,
                        registered=registered, allow_titles=True, **kw)

    def test_open_and_claimed_terms_alert_once(self):
        """New sites on a new word are expected (the user, 2026-10-09): it still alerts."""
        state = {}
        first = self.run_at(state, NOW)
        self.assertEqual(first["alerts"], ["qwen image 2.1 online free", "dressmaker"])
        self.assertEqual(state["terms"]["dressmaker"]["verdict"], "claimed")
        second = self.run_at(state, NOW + dt.timedelta(hours=1))
        self.assertEqual(second["new_terms"], [])
        self.assertEqual(second["checks"], [])
        self.assertEqual(second["alerts"], [])

    def test_an_open_term_is_rechecked_and_reported_when_someone_claims_it(self):
        state = {}
        self.run_at(state, NOW)
        self.pages["qwen image 2.1 online free"] = "dressmaker_wiki.json"  # page one now has a fresh site
        later = self.run_at(state, NOW + dt.timedelta(hours=7))
        self.assertEqual(later["claimed_since_open"], ["qwen image 2.1 online free"])

    def test_collect_only_leaves_terms_queued_for_the_next_run(self):
        state = {}
        self.run_at(state, NOW, serp=None)
        self.assertIsNone(state["terms"]["qwen image 2.1 online free"]["verdict"])
        nxt = self.run_at(state, NOW + dt.timedelta(hours=1))
        self.assertEqual(len(nxt["checks"]), 2)

    def test_page_one_reads_are_spaced_out(self):
        waits = []
        state = {}
        run_once(state=state, now=NOW, collectors=[self.collect], serp=self.serp,
                 registered=registered, allow_titles=True, pause_between_checks=20,
                 sleeper=waits.append)
        self.assertEqual(waits, [20])

    def test_the_check_budget_is_respected_and_the_rest_noted(self):
        state = {}
        report = self.run_at(state, NOW, max_checks=1)
        self.assertEqual(len(report["checks"]), 1)
        self.assertIn("1 term(s) left", report["notes"][-1])

    def trends_only(self, state, newness):
        collect = lambda: ([{"term": "snake game google online", "check_query": "snake game google online",  # noqa: E731
                             "source": "trends", "signal": "+1,300%", "kind": "term",
                             "detail": ""}], [])
        return run_once(state=state, now=NOW, collectors=[collect],
                        serp=lambda q: saved("qwen_image_2.1.json"),
                        registered=registered, newness=newness)

    def test_an_old_query_that_spiked_does_not_alert(self):
        state = {}
        report = self.trends_only(state, newness=lambda t: False)
        self.assertEqual(report["alerts"], [])
        self.assertEqual(state["terms"]["snake game google online"]["verdict"], "held")

    def test_a_lab_reannouncing_an_old_model_does_not_alert(self):
        """`gpt-6`: in @OpenAI's posts this week, launched in June."""
        collect = lambda: ([{"term": "gpt-6 free", "check_query": "gpt-6 free", "source": "x-labs",  # noqa: E731
                             "signal": "@OpenAI", "kind": "term", "detail": ""}], [])
        state = {}
        report = run_once(state=state, now=NOW, collectors=[collect],
                          serp=lambda q: saved("qwen_image_2.1.json"),
                          registered=registered, newness=lambda t: False)
        self.assertEqual(report["alerts"], [])
        self.assertEqual(state["terms"]["gpt-6 free"]["verdict"], "held")

    def test_newness_not_read_leaves_the_term_for_the_next_run(self):
        state = {}
        report = self.trends_only(state, newness=lambda t: None)
        self.assertEqual(report["alerts"], [])
        self.assertEqual(state["terms"]["snake game google online"]["verdict"], "unchecked")

    def test_sources_take_turns_so_one_cannot_spend_the_budget(self):
        noisy = lambda: ([{"term": f"trend {i} generator", "check_query": f"trend {i} generator",  # noqa: E731
                           "source": "trends", "signal": "", "kind": "term", "detail": ""}
                          for i in range(5)], [])
        state = {}
        report = run_once(state=state, now=NOW, collectors=[noisy, self.collect],
                          serp=lambda q: saved("qwen_image_2.1.json"),
                          registered=registered, max_checks=3, allow_titles=True)
        self.assertEqual([c["term"] for c in report["checks"]],
                         ["qwen image 2.1 online free", "dressmaker", "trend 0 generator"])

    def test_summary_lists_open_terms(self):
        state = {}
        report = self.run_at(state, NOW)
        text = summary_markdown(state, report, allow_titles=True)
        self.assertIn("| qwen image 2.1 online free |", text)
        self.assertIn("已有新站在做", text)
        self.assertIn("dressmakerwiki.com（2026-09-22）", text)


if __name__ == "__main__":
    unittest.main()
