"""Hourly new-word watch: find new words before the other new sites do.

Written after the first manual sweep (`data/raw/new-word-hunt-2026-09-29/`)
found twenty-odd genuine new words and could build none: every one already had
dedicated sites registered zero to three days earlier, several before the thing
they cover had launched. The method in
`skills/keyword-validation/references/new-words.md` was right; a once-a-day
manual pass was simply too slow. The 2026-03 contest winner caught his word
while it was still on page two of Trends' related queries.

Each run does two things:

1. **Collect** candidate terms from four sources, the ones 哥飞 names:
   Google Trends rising queries, Steam's popular new and upcoming games, the X
   accounts of AI labs (versioned model names), and high-engagement X posts
   whose linked site was registered within the last month.
2. **Check** the new ones on Google page one, through the user's own Chrome,
   and decide whether a dedicated site already exists. Registration dates come
   from RDAP, the registries' own record, not from the SERP annotator.

Verdicts:

- ``claimed`` — page one carries a domain registered within ``fresh_days``, or
  a dedicated site on a free host (``*.vercel.app`` and the like). Someone is
  already racing for this word.
- ``held`` — page one is occupied by more than ``max_established`` real sites
  (media, big tools, older sites named after the term); for a game, by an
  older fan site or two of the guide sites that own every big release; or the
  term is a spike on a query that was searched long before (Trends only).
  This is also what keeps sports scores and news from being reported as
  openings.
- ``open`` — neither. This is the only verdict that raises an alert.
- ``unchecked`` — page one could not be read. Never treated as open.

State persists between runs, so a term is alerted once, and an open term is
re-checked every few hours to report when someone claims it.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from html import unescape
from pathlib import Path
from typing import Any, Callable

from .trend_api import TrendApiError, TrendRateLimited, fetch_rising_queries

# Tool words, not topics. `game` and `trend` returned NFL fixtures and the Dow;
# `ai` and `prompt` returned news. The target is a tool for a problem, so the
# seeds are the words people put after a problem when they want a tool.
# Concrete tool phrases, not roots. A bare root (`extractor`, `simulator`)
# surfaced extractor fans and Steam games on 2026-10-10; a phrase people
# already use a tool site for surfaces the new variants of that tool — a new
# format, platform or model attached to it. Chosen with the user from 哥飞's
# 常见搭配 (Obsidian note 00d) and the tool inventories of tinywow and veed.io.
TOOL_PHRASE_SEEDS = (
    # format conversion
    "pdf to word", "pdf converter", "image converter", "video converter", "mp4 to mp3",
    "mp4 to gif", "webp to png", "heic to jpg", "png to svg", "csv to json", "epub to pdf",
    "youtube to mp3", "unit converter", "currency converter", "time zone converter",
    # generators
    "qr code generator", "password generator", "name generator", "font generator",
    "username generator", "barcode generator", "invoice generator", "meme generator",
    "logo maker", "ai image generator", "ai art generator", "ai video generator",
    "text to speech", "ai voice generator", "ai music generator",
    # editing and processing
    "photo editor", "video editor", "pdf editor", "background remover", "image upscaler",
    "image resizer", "video compressor", "pdf compressor", "watermark remover",
    "collage maker", "gif maker", "subtitle generator", "speech to text", "image to text",
    "image to video",
    # checking and calculating
    "grammar checker", "plagiarism checker", "ai detector", "word counter",
    "character counter", "percentage calculator", "age calculator", "gpa calculator",
    "aspect ratio calculator",
    # platform downloaders (Threads launched, a Threads video downloader followed)
    "tiktok downloader", "instagram downloader", "twitter video downloader",
    # templates and small tools
    "tier list maker", "wheel spinner", "random name picker", "bracket generator",
    "resume template", "calendar template", "prompt generator",
)
# Where new 玩法 surface: the hotel lobby AI-video trend first showed up as
# rising queries under `ai video`. What comes up under these is a lead — a new
# trend's name — and is expanded into the tool searches around it.
PLAY_SEEDS = ("ai video", "ai image", "ai filter", "ai trend", "ai photo")
DEFAULT_SEEDS = TOOL_PHRASE_SEEDS + PLAY_SEEDS
SEEDS_PER_RUN = 8
_PHRASE_WORDS = {w for p in TOOL_PHRASE_SEEDS for w in p.split()} | {"image", "video", "photo", "text", "file"}
SUGGEST_URL = "https://suggestqueries.google.com/complete/search?{query}"
# What a lead name is expanded with. Bare names suggest `release date`, `reddit`.
LEAD_SUFFIXES = ("", "free", "online", "generator", "how to", "template", "ai")
HF_API = "https://huggingface.co/api/{kind}?sort=trendingScore&direction=-1&limit={limit}"
# Consumer-facing model types: the ones people want a web page for.
HF_TOOL_PIPELINES = {
    "text-to-image", "image-to-image", "image-to-video", "text-to-video",
    "text-to-speech", "text-to-audio", "audio-to-audio", "automatic-speech-recognition",
    "image-segmentation", "depth-estimation", "image-to-3d", "text-to-3d",
    "video-to-video", "audio-to-audio",
}
_NSFW = re.compile(r"uncensored|nsfw|nude|abliterated|porn|hentai|lewd", re.I)
# Repo-name parts that are packaging, not a name: sizes, quantisation, variants.
_REPO_JUNK = re.compile(
    r"^(\d+(\.\d+)?[bmk]|a\d+b|e\d+|gguf|awq|gptq|fp8|fp16|bf16|int4|int8|q\d.*|exl2|mlx|"
    r"instruct|chat|base|it|hf|aio|loras?|experimental|demo|rapid|diffusers|safetensors|"
    r"v\d+|dgx|spark)$", re.I)
# Accounts that post new AI tools, effects and prompt trends daily, usually
# before anyone else — 哥飞's "find who always posts first and follow them all".
# Chosen on 2026-10-10 from their last three days of posts.
DEFAULT_X_CURATORS = ("minchoi", "EHuanglu", "techhalla", "godofprompt", "Artedeingenio")
# Search is a secondary net. X returns almost nothing for operator-heavy
# queries; short phrases did better (2026-10-10), and topic words like
# "trend" alone drowned in politics and crypto.
_X_EXCLUDE = "-crypto -xrp -bitcoin -btc -token -giveaway -airdrop -election"
DEFAULT_X_TREND_QUERIES = (
    f'"new ai trend" min_faves:50 {_X_EXCLUDE}',
    f'"viral ai trend" min_faves:50 {_X_EXCLUDE}',
    f'"ai trend" (tiktok OR capcut OR instagram) min_faves:50 {_X_EXCLUDE}',
)
# Capitalised names in trend posts that are platforms or tools, not the trend.
_NOT_A_TREND = {
    "ai", "tiktok", "instagram", "capcut", "chatgpt", "gemini", "claude", "grok", "x",
    "youtube", "reels", "higgsfield", "kling", "runway", "midjourney", "openai", "google",
    "meta", "veo", "sora", "the", "this", "how", "new", "viral", "trend", "free", "video",
    "photo", "filter", "template", "here", "step", "prompt", "tutorial", "i", "you", "we",
}
DEFAULT_LAB_HANDLES = (
    "OpenAI", "GoogleDeepMind", "GeminiApp", "AnthropicAI", "xai",
    "Alibaba_Qwen", "Kling_ai", "runwayml", "bfl_ml", "MiniMax__AI",
    "deepseek_ai", "AIatMeta", "midjourney", "LumaLabsAI", "higgsfield_ai",
    "krea_ai", "pika_labs", "ideogram_ai", "elevenlabsio", "Hailuo_AI",
)
DEFAULT_X_LINK_QUERY = "min_faves:1000 filter:links -filter:replies lang:en"
STEAM_FILTERS = ("popularcomingsoon", "popularnew")
STEAM_URL = ("https://store.steampowered.com/search/results/?filter={filter}"
             "&infinite=1&count=50&cc=us&l=english")
RDAP_URL = "https://rdap.org/domain/{domain}"

# Trends rising queries are mostly sport, weather and news. None of it is a site.
_NOISE = re.compile(
    r"\b(vs\.?|versus|score|scores|tonight|game today|schedule|standings|"
    r"weather|forecast|storm|hurricane|tornado|earthquake|outage|death|died|"
    r"dies|obituary|arrest(?:ed)?|shooting|stocks?|stock price|election|polls?|"
    r"nfl|nba|mlb|nhl|ncaa|wnba|mls|ufc|wwe|aew|playoffs?|near me|"
    r"where to watch|how to watch|football|soccer|basketball|baseball|hockey|"
    r"outfits?|fashion|dow jones|nasdaq|sale|deals?|coupon|discount|promo code|"
    # 2026-10-10: adult sites, county offices and outage checks rode the tool roots.
    r"chaturbate|onlyfans|porn|xxx|nsfw|nude|hentai|county|recorder of deeds|"
    r"court|clerk|dmv|down detector|is down|server status|"
    # Kitchen appliances share the word `maker` with tools.
    r"coffee maker|ice maker|bread maker|pasta maker|waffle maker|popcorn maker|"
    r"smoothie maker|espresso maker|key maker)\b",
    re.I,
)
# Trivia and questions from quiz sites ride Trends as Breakouts too.
_QUESTION = re.compile(r"\?|^(who|what|which|when|where|why|is|are|does|did|was)\b", re.I)
MAX_QUERY_WORDS = 8


def is_noise(query: str) -> bool:
    return bool(_NOISE.search(query) or _QUESTION.search(query)
                or len(query.split()) > MAX_QUERY_WORDS)
# Words that say nothing about which site a result belongs to.
_GENERIC = {
    "ai", "the", "a", "an", "of", "and", "for", "to", "how", "make", "free",
    "online", "game", "games", "wiki", "guide", "generator", "maker",
    "template", "video", "image", "app", "tool", "what", "is", "best", "new",
    "trend", "prompt", "prompts", "filter", "with", "in", "on",
}
# Where people talk. Their presence on page one is the opening, not the wall.
_DISCUSSION = {
    "reddit.com", "x.com", "twitter.com", "youtube.com", "tiktok.com",
    "instagram.com", "facebook.com", "threads.com", "threads.net", "quora.com",
    "discord.com", "discord.gg", "steamcommunity.com", "linkedin.com",
    "medium.com", "pinterest.com", "ycombinator.com", "substack.com",
}
# The thing itself and its storefronts: official pages a new site sits beside.
_PLATFORM = {
    "steampowered.com", "wikipedia.org", "github.com", "huggingface.co",
    "apple.com", "google.com", "itch.io", "fandom.com", "imdb.com",
    "amazon.com", "steamdb.info", "xbox.com", "playstation.com",
    "nintendo.com", "wiktionary.org", "wikidata.org", "epicgames.com",
    "wiki.gg",  # a wiki farm like Fandom: franchise wikis, not new-word racers
}
# Free hosts where the subdomain is the site.
_SHARED_HOSTS = {
    "vercel.app", "netlify.app", "pages.dev", "github.io", "web.app",
    "firebaseapp.com", "onrender.com", "blogspot.com", "wordpress.com",
    "wiki.gg", "gitbook.io", "notion.site", "carrd.co",
}
# Sites that own guide queries for big games. Two of them on page one and a new
# fan site is not going to outrank them.
_GUIDE_SITES = {
    "ign.com", "game8.co", "fextralife.com", "powerpyx.com", "gamerant.com",
    "thegamer.com", "polygon.com", "sportskeeda.com", "dexerto.com",
    "pcgamer.com", "gamespot.com", "eurogamer.net", "rockpapershotgun.com",
    "screenrant.com", "gosunoob.com", "gamewith.net", "progameguides.com",
    "mobalytics.gg", "icy-veins.com", "maxroll.gg", "wowhead.com", "gamesradar.com",
}
_GAME_STORES = {"steampowered.com", "steamdb.info", "itch.io", "xbox.com",
                "playstation.com", "nintendo.com", "epicgames.com", "gog.com"}
_GAME_SITES = {"fandom.com", "wiki.gg", "pcgamingwiki.com", "mobygames.com",
               "igdb.com", "metacritic.com", "howlongtobeat.com", "gamespot.com"}
_GAME_WORDS = re.compile(r"\b(steam|game|demo|switch|ps5|xbox|walkthrough|gameplay|"
                         r"release date|official site)\b", re.I)


def _about_the_game(name: str, results: list[dict[str, Any]]) -> bool:
    """Is page one about this game at all? A store page, or a title naming it as a game.

    `ace combat 8 wiki`: the maker's `Official Site` and PCGamingWiki name it.
    `fsh wiki`: hormone pages name FSH but nothing says game.
    """
    for row in results:
        site = site_of(row.get("host", ""))
        if site in _GAME_STORES:
            return True
        title = (row.get("title") or "").lower()
        if name in title and (_GAME_WORDS.search(title)
                              or site.split(".", 1)[-1] in _GAME_SITES or site in _GAME_SITES):
            return True
    return False


_SECOND_LEVEL = {"co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go"}
_LINK_SKIP = {"x.com", "twitter.com", "t.co", "pic.x.com", "pic.twitter.com"}

# ASCII boundaries on purpose: X translates posts into the reader's language,
# and a product name sitting against a Chinese character is still a name.
_VERSIONED = re.compile(
    r"(?<![A-Za-z0-9-])("
    r"[A-Z][A-Za-z]+(?:[ -][A-Z][A-Za-z]+)*"
    r"[ -]v?\d+(?:\.\d+){0,2}"
    r"(?:[ -](?:Flash-Lite|Flash|Pro|Turbo|Lite|Mini|Max|Ultra|Plus|Nano|Fast))?"
    r")(?![A-Za-z0-9]|\.\d)"
)
# Sentence words that precede a name in English posts: "Meet All-New Kling 4.0".
_LEADING = {"introducing", "meet", "new", "all-new", "announcing", "try", "today",
            "now", "the", "our", "with", "using", "on", "in", "for", "launching",
            "welcome", "say", "hello", "hi", "here", "is", "and", "just"}
_NOT_A_PRODUCT = {
    "day", "top", "part", "step", "chapter", "episode", "season", "level",
    "round", "phase", "version", "page", "vol", "no", "covid", "rule", "tier",
    "week", "month", "year", "q", "h", "series", "gen z",
    "pro", "plus", "max", "ultra", "team", "plan", "free", "basic", "premium",
}
_DOMAIN = re.compile(r"(?<![\w.@-])((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,})(?![\w-])", re.I)

# A search is tool-shaped when it names what the searcher wants done.
_TOOL = re.compile(
    r"\b(generator|maker|creator|builder|converter|convert|checker|check|calculator|"
    r"calc|editor|edit|template|templates|online|free|tool|tools|app|upscaler|upscale|"
    r"remover|remove|enhancer|downloader|download|extractor|translator|detector|"
    r"compressor|resizer|planner|tracker|finder|counter|simulator|test|quiz|filter|"
    r"effect|swap|api|prompts?|how to make|how to use|translator|translate|uploader|"
    r"analyzer|analyser|evaluator|scraper|recorder|optimizer|scheduler|viewer|notifier|"
    r"verifier|comparator|compiler|interpreter|syncer)\b", re.I)
# Words that carry no category: dropped when naming the tool a term belongs to.
_FILLER = {"free", "online", "best", "how", "to", "use", "make", "the", "a", "an", "for",
           "with", "without", "no", "watermark", "unlimited", "2025", "2026", "reddit"}


def is_tool_query(query: str) -> bool:
    return bool(_TOOL.search(query))


# A word that by itself says "I want to use a tool on a website".
_STRONG_TOOL = re.compile(
    r"\b(online|free|generator|converter|convert|calculator|maker|creator|editor|template|"
    r"templates|checker|compiler|formatter|validator|randomizer|picker|translator|"
    r"downloader|counter|compressor|resizer|upscaler|remover|spinner|"
    r"to (?:mp3|mp4|gif|png|jpg|jpeg|svg|pdf|word|text|video|json|csv|epub)|"
    r"tool|tools|no sign up|prompts?)\b", re.I)
# What a tool page's title says. Used to see whether page one is tool pages.
_TOOL_PAGE = re.compile(
    r"\b(generator|converter|convert|calculator|maker|creator|editor|checker|optimizer|"
    r"planner|tracker|viewer|compiler|downloader|translator|template|templates|simulator|"
    r"counter|extractor|formatter|validator|finder|picker|randomizer|tool|tools|online)\b", re.I)


# Can one person ship it as a static page, with no server and no model bill?
# AI generation, voice, downloading from a platform (CORS), scraping and
# translation need a backend; AI-video trends like hotel lobby and Burning
# Bridges were taken within days by aggregators that already run generators.
_NEEDS_BACKEND = re.compile(
    r"\b(ai|gpt|llm|chatbot|text to speech|tts|voice|speech to text|transcribe|"
    r"transcription|song|music video|avatar|face ?swap|deepfake|upscale|upscaler|enhancer|"
    r"remove background|background remover|downloader|download|scraper|api|lora|"
    r"translate|translator|unlimited|live tracker|live tracking|live score|"
    r"down detector|server status)\b", re.I)
_FRONTEND_TOOL = re.compile(
    r"\b(converter|convert|calculator|calc|checker|check|editor|template|grid|counter|"
    r"timer|planner|tracker|viewer|comparator|simulator|quiz|test|generator|maker|"
    r"compiler|formatter|validator|picker|wheel|randomizer|code|codes|prompts?)\b", re.I)


# "video generator" is a model even without the word AI.
_MEDIA_GENERATION = re.compile(
    r"\b(video|image|photo|picture|art|music|song|voice|anime|portrait|headshot|cartoon)s?\b"
    r".*\b(generator|creator|maker)\b", re.I)


def build_kind(term: str) -> str:
    """`frontend`, `backend` or `unknown`: how a newcomer could build the tool.

    A heuristic on the search alone. `frontend` means a static page can do it
    (a converter, a calculator, a save editor, a grid maker, a non-AI
    generator); `backend` means it needs a server or a model (anything AI,
    voice, downloads from a platform, scraping).
    """
    if _NEEDS_BACKEND.search(term) or _MEDIA_GENERATION.search(term):
        return "backend"
    if _FRONTEND_TOOL.search(term):
        return "frontend"
    return "unknown"


_STEAM_ROW = re.compile(
    r'<span class="title">(.*?)</span>.*?search_released[^>]*>\s*(.*?)\s*</div>', re.S)

# X translates posts into the reader's language, which hides trend names
# (2026-10-09: a 169K-like post about a Japanese AI trend arrived in Chinese).
# Each translated post carries a "Show original" control that only switches
# that post's display; it changes no setting and posts nothing. It is pressed
# before reading.
_X_POSTS = r"""(async () => {
  const originals = [...document.querySelectorAll('article [role="button"], article button, article span')]
    .filter(b => /^(显示原文|Show original)$/.test((b.innerText || '').trim()));
  originals.forEach(b => { try { b.click(); } catch (e) {} });
  if (originals.length) await new Promise(r => setTimeout(r, 1200));
  return [...document.querySelectorAll('article')].map(a => {
    const tm = a.querySelector('time');
    const t = a.querySelector('[data-testid="tweetText"]');
    const bits = [...a.querySelectorAll('a[href], [data-testid="card.wrapper"] span')]
      .map(x => (x.innerText || '').trim()).filter(Boolean);
    return {when: tm ? tm.getAttribute('datetime') : null,
            text: t ? t.innerText : '', lang: t ? t.getAttribute('lang') : null, links: bits};
  });
})()"""


class WatchError(RuntimeError):
    """A run could not complete. Individual source failures are notes, not this."""


# ---------------------------------------------------------------- terms


def normalise(term: str) -> str:
    term = re.sub(r"[™®©]", "", unescape(term)).lower()
    return re.sub(r"\s+", " ", term).strip(" .:-")


def core_tokens(term: str) -> list[str]:
    """The tokens a site's domain must contain to count as named after `term`.

    Short or numeric tokens only count when nothing longer is left, so
    `my 9 games` needs both `my` and `9` while `kling 4.0` needs only `kling`.
    """
    tokens = [t for t in re.findall(r"[a-z0-9]+", normalise(term)) if t not in _GENERIC]
    strong = [t for t in tokens if len(t) >= 3 and not t.isdigit()]
    return strong or tokens


def site_of(host: str) -> str:
    """The unit that is one site: the registrable domain, or the subdomain on a free host."""
    host = host.lower().split(":")[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL:
        base = ".".join(parts[-3:])
    else:
        base = ".".join(parts[-2:]) if len(parts) >= 2 else host
    if base in _SHARED_HOSTS and len(parts) > len(base.split(".")):
        return ".".join(parts[-(len(base.split(".")) + 1):])
    return base


def _on_shared_host(site: str) -> bool:
    return any(site.endswith("." + h) for h in _SHARED_HOSTS)


def _label(site: str) -> str:
    return re.sub(r"[^a-z0-9]", "", site.split(".")[0])


def is_named_after(site: str, term: str) -> bool:
    tokens = core_tokens(term)
    label = _label(site)
    return bool(tokens) and all(t in label for t in tokens)


def _candidate(term: str, source: str, signal: str, *, check_query: str | None = None,
               kind: str = "term", detail: str = "", name: str | None = None,
               lead: str | None = None) -> dict[str, Any]:
    return {"term": normalise(term), "check_query": check_query or normalise(term),
            "source": source, "signal": signal, "kind": kind, "detail": detail,
            "name": normalise(name) if name else normalise(term), "lead": lead}


_EDITION = re.compile(r"\s+-\s+.*\b(edition|remaster(?:ed)?|remake|deluxe|definitive)\b.*$", re.I)
_ADD_ON = re.compile(r"\b(soundtrack|dlc|season pass|expansion|bundle|supporter pack)\b|\s-\s", re.I)


def game_name(title: str) -> str | None:
    """What people type for a game: `ace combat 8`, not `ace combat 8: wings of theve`.

    A subtitle is dropped when the part before the colon is a numbered sequel.
    Add-ons (soundtracks, DLC, `Base Game - Road Trip: Ford`) are not games and
    return None.
    """
    name = _EDITION.sub("", normalise(title))
    if _ADD_ON.search(name):
        return None
    head = name.split(":")[0].strip()
    return head if ":" in name and re.search(r"\d", head) else name


# ---------------------------------------------------------------- collectors


def collect_trends(
    seeds: tuple[str, ...] | list[str] = DEFAULT_SEEDS,
    *,
    geo: str = "US",
    time_range: str = "now 1-d",
    min_growth: int = 300,
    require_strong: bool = True,
    fetch: Callable[..., list[dict[str, Any]]] = fetch_rising_queries,
    sleeper: Callable[[float], None] = time.sleep,
    pause: float = 3.0,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Rising related queries per seed, with sport, news and filler removed.

    Filler: Trends pads thin lists with generic queries (`how to make sushi`,
    `healthy cooking tools`, `wellness gadgets`) marked Breakout. Every real
    rising query seen so far under these seeds shared a word with its seed, and
    no filler did, so a query that shares no word with the seed it came under is
    dropped. Brand-new names without the seed's words (`genjutsu`) are lost
    here; the X labs source is what catches those.

    A rate limit stops Trends for the rest of the run and is recorded — the
    seeds not read are not seeds with nothing rising.
    """
    notes: list[str] = []
    seen: dict[str, dict[str, Any]] = {}
    under: dict[str, set[str]] = {}
    for index, seed in enumerate(seeds):
        if index:
            sleeper(pause)
        try:
            rows = fetch(seed, geo=geo, time_range=time_range)
        except TrendRateLimited as exc:
            notes.append(f"trends: rate-limited at seed {seed!r}; "
                         f"{len(seeds) - index} seeds not read ({exc})")
            break
        except (RuntimeError, urllib.error.URLError, OSError, ValueError) as exc:
            # RuntimeError covers TrendApiError and the browser's CdpError: a seed
            # that could not be read is noted, never allowed to end the run.
            notes.append(f"trends: seed {seed!r} not read ({str(exc)[:160]})")
            continue
        for row in rows:
            query = normalise(row.get("query", ""))
            if not query or is_noise(query):
                continue
            growth = row.get("growth_pct")
            if not row.get("breakout") and (growth is None or growth < min_growth):
                continue
            if not set(seed.split()) & set(query.split()):
                continue
            # Under a tool phrase, only what still asks for a tool counts; under
            # a play seed the query is a lead and is expanded later.
            if require_strong and not _STRONG_TOOL.search(query):
                continue
            under.setdefault(query, set()).add(seed)
            best = seen.get(query)
            rank = float("inf") if row.get("breakout") else growth
            if best is None or rank > best["_rank"]:
                seen[query] = {"_rank": rank, "signal": row.get("growth", ""), "seed": seed}

    out = []
    for query, info in seen.items():
        out.append({**_candidate(query, "trends", f"{info['signal']} under {info['seed']!r}"),
                    "_rank": info["_rank"]})
    out.sort(key=lambda c: c["_rank"], reverse=True)
    for c in out:
        c.pop("_rank")
    return out, notes


def parse_steam(html: str) -> list[tuple[str, str]]:
    return [(unescape(re.sub(r"<[^>]+>", "", n)).strip(), re.sub(r"\s+", " ", d).strip())
            for n, d in _STEAM_ROW.findall(html)]


def _steam_date(text: str) -> dt.date | None:
    for fmt in ("%b %d, %Y", "%d %b, %Y", "%B %d, %Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def collect_steam(
    *,
    today: dt.date,
    window_days: int = 14,
    filters: tuple[str, ...] = STEAM_FILTERS,
    fetcher: Callable[[str], str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Games released or releasing within `window_days` of today, checked as `<name> wiki`.

    Undated entries (`Q3 2026`, `Coming soon`) are skipped and counted: a
    release month is not a date the race starts on.
    """
    fetcher = fetcher or _get_json_html
    notes: list[str] = []
    out: dict[str, dict[str, Any]] = {}
    for name in filters:
        try:
            rows = parse_steam(fetcher(STEAM_URL.format(filter=name)))
        except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
            notes.append(f"steam: {name} not read ({exc})")
            continue
        undated = 0
        for title, released in rows:
            date = _steam_date(released)
            if date is None:
                undated += 1
                continue
            if abs((date - today).days) > window_days:
                continue
            short = game_name(title)
            if short is None:
                continue
            when = "releases" if date >= today else "released"
            out.setdefault(short, _candidate(
                title, "steam", f"{when} {date.isoformat()}",
                check_query=f"{short} wiki", kind="title", detail=name, name=short))
        if undated:
            notes.append(f"steam: {name}: {undated} titles without a day-precise date skipped")
    return list(out.values()), notes


def seed_batch(state: dict[str, Any], seeds: tuple[str, ...] | list[str],
               per_run: int = SEEDS_PER_RUN) -> list[str]:
    """The next `per_run` seeds, cycling through the whole list across runs.

    Thirty-five seeds every hour would be the request pattern Trends punishes;
    eight per run covers every seed in about five hours.
    """
    seeds = list(seeds)
    if len(seeds) <= per_run:
        return seeds
    start = state.get("seed_cursor", 0) % len(seeds)
    state["seed_cursor"] = (start + per_run) % len(seeds)
    return (seeds + seeds)[start:start + per_run]


def hf_lead_name(repo_id: str) -> str | None:
    """`Lightricks/LTX-2.5` → `ltx 2.5`; packaging such as -27B or -GGUF is dropped."""
    name = repo_id.split("/")[-1]
    parts = [p for p in re.split(r"[-_ ]+", name) if p and not _REPO_JUNK.match(p)]
    if not parts:
        return None
    return normalise(" ".join(parts[:4]))


def collect_hf_trending(
    *,
    today: dt.date,
    fetcher: Callable[[str], list[dict[str, Any]]] | None = None,
    max_age_days: int = 45,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], list[str]]:
    """New consumer-facing models and Spaces trending on Hugging Face.

    Small teams' and open models: the place a new tool word starts before the
    aggregators wrap it, unlike the big labs, whose launches are wrapped the
    same day. Only models of a consumer type and Spaces younger than
    `max_age_days` are kept; adult-content repos are skipped.
    """
    fetcher = fetcher or _get_json
    notes: list[str] = []
    out: dict[str, dict[str, Any]] = {}
    for kind in ("models", "spaces"):
        try:
            rows = fetcher(HF_API.format(kind=kind, limit=limit))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            notes.append(f"hf: {kind} not read ({exc})")
            continue
        for row in rows:
            repo = row.get("id") or ""
            created = (row.get("createdAt") or "")[:10]
            try:
                age = (today - dt.date.fromisoformat(created)).days
            except ValueError:
                continue
            if age > max_age_days or _NSFW.search(repo):
                continue
            if kind == "models" and row.get("pipeline_tag") not in HF_TOOL_PIPELINES:
                continue
            name = hf_lead_name(repo)
            if not name or len(name) < 3:
                continue
            what = row.get("pipeline_tag") or row.get("sdk") or kind
            lead = out.setdefault(name, _candidate(
                name, "hf", f"HF {kind[:-1]} {repo} ({what}, created {created})", detail=repo))
            lead["pipeline"] = row.get("pipeline_tag")
    return list(out.values()), notes


_QUOTED = re.compile(r"[\"“”‘’'《「]([A-Za-z][A-Za-z0-9' &-]{2,40})[\"“”‘’'》」]")
_CAP_PHRASE = re.compile(r"(?<![A-Za-z0-9])((?:[A-Z][a-zA-Z0-9']+)(?:[ -][A-Z][a-zA-Z0-9']+){0,3})")
_HASHTAG = re.compile(r"#([A-Za-z][A-Za-z0-9]{3,40})")


def trend_names(posts: list[dict[str, Any]], *, min_posts: int = 2) -> list[tuple[str, int]]:
    """Names of trends that several posts mention: `Hotel Lobby`, `#HotelLobbyTrend`.

    Posts arrive translated into the reader's language; the names stay in Latin
    script. A name counts once per post; platforms and tool brands are not
    trends.
    """
    counts: dict[str, int] = {}
    unique = {(p.get("text") or "").strip(): p for p in posts if (p.get("text") or "").strip()}
    for text in unique:
        seen: set[str] = set()
        for quoted in _QUOTED.findall(text):
            words = [w for w in quoted.split() if w.lower() not in _NOT_A_TREND]
            if 1 <= len(words) <= 5:
                seen.add(normalise(" ".join(words)))
        for tag in _HASHTAG.findall(text):
            words = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", tag)
            words = [w for w in words if w.lower() not in ("trend", "challenge", "ai", "viral")]
            if words:
                seen.add(normalise(" ".join(words)))
        for phrase in _CAP_PHRASE.findall(text):
            words = [w for w in re.split(r"[ -]", phrase) if w.lower() not in _NOT_A_TREND]
            # One capitalised word is usually a sentence start (`Meanwhile`) or a
            # place; a trend name from prose needs two. Hashtags may be one word.
            if len(words) >= 2 and not all(w.isupper() and len(w) <= 3 for w in words):
                seen.add(normalise(" ".join(words)))
        for name in seen:
            if len(name) >= 4:
                counts[name] = counts.get(name, 0) + 1
    return sorted(((n, c) for n, c in counts.items() if c >= min_posts), key=lambda kv: -kv[1])


def collect_x_trends(
    *,
    reader: Callable[[str], list[dict[str, Any]]],
    today: dt.date,
    queries: tuple[str, ...] = DEFAULT_X_TREND_QUERIES,
    curators: tuple[str, ...] | list[str] = DEFAULT_X_CURATORS,
    since_days: int = 3,
    sink: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """New 玩法 from ordinary users' posts: the trend names several posts share.

    X shows posts translated into the reader's language, and a translated
    trend name cannot be extracted (2026-10-09: a 169K-like post about a new
    Japanese AI video trend arrived entirely in Chinese). So the posts
    themselves go to `sink`, to be read by a person; the extracted names are a
    secondary signal.
    """
    since = (today - dt.timedelta(days=since_days)).isoformat()
    posts: list[dict[str, Any]] = []
    notes: list[str] = []
    for handle in curators:
        try:
            timeline = reader(f"https://x.com/{handle}")
        except Exception as exc:  # noqa: BLE001 — one account failing must not stop the rest
            notes.append(f"x-trends: @{handle} not read ({str(exc)[:100]})")
            continue
        posts.extend(p for p in timeline if (p.get("when") or "") >= since)
    for query in queries:
        url = "https://x.com/search?" + urllib.parse.urlencode(
            {"q": f"{query} since:{since}", "src": "typed_query", "f": "top"})
        try:
            posts.extend(reader(url))
        except Exception as exc:  # noqa: BLE001 — one search failing must not stop the rest
            notes.append(f"x-trends: search not read ({str(exc)[:100]})")
    if sink is not None:
        seen_text: set[str] = set()
        for post in posts:
            text = (post.get("text") or "").strip()
            if text and text not in seen_text:
                seen_text.add(text)
                sink.append({"when": post.get("when"), "text": text[:400]})
    out = [_candidate(name, "x-trends", f"named in {count} trend post(s)")
           for name, count in trend_names(posts)]
    notes.append(f"x-trends: {len(posts)} post(s) read")
    return out, notes


def versioned_names(text: str) -> list[str]:
    """Product names with a version number: `Kling 4.0 Flash`, `Qwen-Image-2.1`."""
    names = []
    for match in _VERSIONED.finditer(text):
        words = match.group(1).strip(" -").split(" ")
        while len(words) > 1 and words[0].lower() in _LEADING:
            words = words[1:]
        name = " ".join(words)
        if re.fullmatch(r"v?\d+(?:\.\d+)*", name):
            continue
        head = re.split(r"[ -]", name)[0].lower()
        number = re.findall(r"\d+(?:\.\d+)*", name)[-1]
        if head in _NOT_A_PRODUCT or re.fullmatch(r"(19|20)\d\d", number):
            continue
        if "." not in number and int(number) >= 100:
            continue  # `ChatGPT Pro 500` is a price; versions are small numbers
        if name not in names:
            names.append(name)
    return names


def collect_x_labs(
    handles: tuple[str, ...] | list[str],
    *,
    reader: Callable[[str], list[dict[str, Any]]],
    since: dt.datetime,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Versioned names in the labs' own posts since `since`."""
    notes: list[str] = []
    out: dict[str, dict[str, Any]] = {}
    for handle in handles:
        try:
            posts = reader(f"https://x.com/{handle}")
        except Exception as exc:  # noqa: BLE001 — one account failing must not stop the rest
            notes.append(f"x-labs: @{handle} not read ({exc})")
            continue
        for post in posts:
            when = _parse_when(post.get("when"))
            if when is None or when < since:
                continue
            for name in versioned_names(post.get("text", "")):
                out.setdefault(normalise(name), _candidate(
                    name, "x-labs", f"@{handle} {when.date().isoformat()}",
                    detail=post.get("text", "")[:160]))
    return list(out.values()), notes


def link_sites(post: dict[str, Any]) -> list[str]:
    found = []
    for bit in [post.get("text", ""), *post.get("links", [])]:
        for domain in _DOMAIN.findall(bit or ""):
            site = site_of(domain)
            if site in _LINK_SKIP or site in _DISCUSSION or site in _PLATFORM:
                continue
            if site not in found:
                found.append(site)
    return found


def collect_x_links(
    *,
    reader: Callable[[str], list[dict[str, Any]]],
    registered: Callable[[str], dt.date | None],
    today: dt.date,
    query: str = DEFAULT_X_LINK_QUERY,
    fresh_days: int = 30,
    since_days: int = 2,
) -> tuple[list[dict[str, Any]], list[str]]:
    """哥飞's automation: popular posts with links, keep the links to brand-new sites.

    The site's name becomes the candidate — a new site many people are sharing
    is a new word that already has one site, and usually room for the next.
    """
    since = (today - dt.timedelta(days=since_days)).isoformat()
    url = "https://x.com/search?" + urllib.parse.urlencode(
        {"q": f"{query} since:{since}", "src": "typed_query", "f": "top"})
    try:
        posts = reader(url)
    except Exception as exc:  # noqa: BLE001
        return [], [f"x-links: search not read ({exc})"]
    shares: dict[str, int] = {}
    for post in posts:
        for site in link_sites(post):
            shares[site] = shares.get(site, 0) + 1
    out = []
    for site, count in sorted(shares.items(), key=lambda kv: -kv[1]):
        created = registered(site)
        if created is None or (today - created).days > fresh_days:
            continue
        out.append(_candidate(
            _label(site), "x-links",
            f"{site} registered {created.isoformat()}, in {count} popular post(s)",
            check_query=_label(site), detail=site))
    return out, []


def google_suggest(query: str, *, timeout: int = 15) -> list[str]:
    """Google's autocomplete for `query`, US English."""
    url = SUGGEST_URL.format(query=urllib.parse.urlencode(
        {"client": "firefox", "hl": "en", "gl": "us", "q": query}))
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return [s for s in json.loads(text)[1] if isinstance(s, str)]


def expand_leads(
    leads: list[dict[str, Any]],
    *,
    suggest: Callable[[str], list[str]] = google_suggest,
    per_lead: int = 6,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Turn new names into the tool-shaped searches people make around them.

    A model or site name is someone else's proper noun, not a site to build;
    `seedance 2.5 free video generator` is a need. Each lead is completed with
    a few suffixes and only completions with a tool word are kept.
    """
    notes: list[str] = []
    out: dict[str, dict[str, Any]] = {}
    for lead in leads:
        name = lead["term"]
        found: list[str] = []
        for suffix in LEAD_SUFFIXES:
            try:
                completions = suggest(f"{name} {suffix}".strip() + (" " if not suffix else ""))
            except (urllib.error.URLError, OSError, ValueError) as exc:
                notes.append(f"suggest: {name!r} not read ({exc})")
                break
            for text in completions:
                term = normalise(text)
                if term != name and is_tool_query(term) and term not in found:
                    found.append(term)
        found = [t for t in found if _relates(t, name, lead.get("source", ""), lead.get("pipeline"))]
        for term in found[:per_lead]:
            out.setdefault(term, _candidate(
                term, lead["source"], f"{lead['signal']} → {name}",
                detail=lead.get("detail", ""), lead=name))
    return list(out.values()), notes


# For names that are also ordinary words (a model called `prism`, `whistle`),
# a completion only counts when it says it is about media or AI.
_MEDIA_CONTEXT = re.compile(
    r"\b(ai|lora|comfyui|huggingface|hugging face|gguf|video|image|photo|picture|voice|"
    r"speech|tts|music|song|audio|avatar|3d|upscale|upscaler|swap|filter|effect|"
    r"template|trend|animation|anime|art)\b", re.I)


# Developer searches: someone wants the weights or the code, which GitHub and
# Hugging Face serve. Their page one is all platforms, which the verdict would
# misread as open, and a web tool is not what they want.
_DEV_INTENT = re.compile(
    r"\b(lora|comfyui|huggingface|hugging face|gguf|checkpoint|workflow|github|api|demo|"
    r"safetensors|weights|fine ?tune|repo)\b", re.I)
# What a Space with no model type must be about, to count.
_SPACE_MEDIA = re.compile(
    r"\b(video|image|photo|voice|speech|audio|music|avatar|3d|upscale|upscaler|swap|"
    r"animation|anime)\b", re.I)
# Words that say a search is about what this kind of model does.
_PIPELINE_CONTEXT = {
    "text-to-image": r"image|photo|picture|art|edit|editor",
    "image-to-image": r"image|photo|picture|art|edit|editor",
    "image-to-video": r"video|animate|animation",
    "text-to-video": r"video|animate|animation",
    "video-to-video": r"video|swap|edit|editor",
    "text-to-speech": r"voice|speech|tts|audio|text to speech",
    "text-to-audio": r"audio|music|song|sound|sfx",
    "audio-to-audio": r"voice|audio|changer|cover",
    "automatic-speech-recognition": r"transcribe|transcription|speech to text|stt|subtitles?|captions?",
    "image-segmentation": r"background|remove|remover|cutout|segment|mask",
    "depth-estimation": r"depth",
    "image-to-3d": r"3d|mesh",
    "text-to-3d": r"3d|mesh",
}


def _relates(term: str, name: str, source: str, pipeline: str | None = None) -> bool:
    """A completion relates to its lead when it contains the whole name, as
    words, and says it is about what the lead is.

    2026-10-09: `prism` (an image-to-video model) completed to `prism free trial
    graphpad` and `prisma ai generator`; `whistle` (speech recognition) to
    `paper whistle template`; `lightning` to Salesforce email templates.
    """
    flat = lambda x: " " + re.sub(r"[-_]+", " ", normalise(x)) + " "  # noqa: E731
    whole = flat(name)
    if whole not in flat(term):
        return False
    rest = flat(term).replace(whole, " ")
    if source == "hf":
        if _DEV_INTENT.search(rest):
            return False
        pattern = _PIPELINE_CONTEXT.get(pipeline or "")
        if pattern:
            return bool(re.search(rf"\b({pattern})\b", rest, re.I))
        # A Space has no model type; a one-word Space name (`Browser`) cannot
        # be told apart from the ordinary word.
        return len(whole.split()) >= 2 and bool(_SPACE_MEDIA.search(rest))
    if source == "x-trends":
        # Same developer exclusion as Hugging Face leads: `minimax h3 how to use
        # lora` wants weights, not a web tool (2026-10-10).
        return bool(_MEDIA_CONTEXT.search(rest)) and not _DEV_INTENT.search(rest)
    return True


# Words that only qualify a tool search; a completion differing by these alone
# is the same search dressed differently, not a new need.
_MODIFIER = re.compile(
    r"^(free|online|app|software|website|site|best|top|easy|fast|quick|simple|safe|"
    r"no|sign|up|signup|login|without|watermark|hd|reddit|google|chrome|firefox|"
    r"extension|android|ios|iphone|mac|windows|pc|mobile|pro|plus|premium|unlimited|"
    r"download|downloadable|printable|pdf|excel|template|templates|\d{4}|\d+|"
    r"usd|eur|gbp|jpy|yen|dollar|dollars|euro|euros|pound|pounds|to|from|by|for|"
    r"with|in|of|and|or|the|a|an|my|your|near|me|"
    r"year|years|month|day|date|week|january|february|march|april|may|june|july|"
    r"august|september|october|november|december|"
    r"generator|converter|convert|calculator|maker|creator|editor|checker|tool|tools|"
    r"doc|docx|word|jpg|jpeg|png|gif|mp3|mp4|svg|txt|csv|json)$", re.I)


def suggest_score(term: str, phrase: str, known_words: set[str]) -> tuple[int, str]:
    """How much a first-seen completion says: 2 new word, 1 new combination, 0 modifiers only.

    `qr code generator for threads` carries a word no completion of any phrase
    has shown: that is what a new word looks like. `image to video ai
    generator free` is old words newly combined, worth a look but after the
    first kind. `currency converter yen to usd` only swaps a modifier.
    """
    base = set(re.findall(r"[a-z0-9]+", normalise(phrase)))
    extra = [w for w in re.findall(r"[a-z0-9]+", normalise(term)) if w not in base]
    content = [w for w in extra if not _MODIFIER.match(w)]
    # Words of the tool phrases themselves (pdf, age, currency…) are old by definition.
    if any(w not in known_words and w not in _PHRASE_WORDS for w in content):
        return 2, "new word"
    if content:
        return 1, "new combination"
    return 0, "modifiers only"


def collect_suggest_new(
    state: dict[str, Any],
    phrases: tuple[str, ...] | list[str] = TOOL_PHRASE_SEEDS,
    *,
    suggest: Callable[[str], list[str]] = google_suggest,
    promote_after: int = 2,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Completions of each tool phrase that Google did not offer before, scored.

    Autocomplete follows what people type now, ahead of Trends' daily rising
    lists. Every completion ever seen is kept in state; one that appears for
    the first time is scored by `suggest_score` and becomes a candidate.
    Google's top ten rotate, so a completion that only swaps a modifier is not
    a candidate until it has been seen in `promote_after` runs — recorded, not
    dropped. The first read of a phrase is only its baseline. The baseline
    grows with every run, so the first days are noisier than later ones.
    """
    seen = state.setdefault("suggest_seen", {})
    sightings = state.setdefault("suggest_sightings", {})
    known_words = {w for comps in seen.values() for c in comps for w in re.findall(r"[a-z0-9]+", c)}
    out: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    baselined = deferred = 0
    for phrase in phrases:
        completions: list[str] = []
        try:
            for query in (phrase, phrase + " "):
                completions += [normalise(c) for c in suggest(query)]
        except (urllib.error.URLError, OSError, ValueError) as exc:
            notes.append(f"suggest-new: {phrase!r} not read ({exc})")
            continue
        completions = [c for c in dict.fromkeys(completions) if c and c != phrase]
        known = seen.get(phrase)
        if known is None:
            seen[phrase] = completions
            baselined += 1
            continue
        for term in completions:
            if term in known or not is_tool_query(term) or is_noise(term):
                continue
            score, why = suggest_score(term, phrase, known_words)
            times = sightings[term] = sightings.get(term, 0) + 1
            if score == 0 and times < promote_after:
                deferred += 1
                continue  # not in `known` yet: seen again next run, promoted then
            signal = f"{why}, new completion of {phrase!r}" + (f", seen {times}×" if times > 1 else "")
            out.setdefault(term, {**_candidate(term, "suggest", signal), "score": score})
            known.append(term)
        seen[phrase] = list(dict.fromkeys(known))
    if baselined:
        notes.append(f"suggest-new: {baselined} phrase(s) read for the first time (baseline only)")
    if deferred:
        notes.append(f"suggest-new: {deferred} modifier-only completion(s) held back until seen again")
    return list(out.values()), notes


def as_leads(label: str, collect: Callable[[], tuple[list[dict[str, Any]], list[str]]],
             suggest: Callable[[str], list[str]] = google_suggest):
    """Wrap a collector of names so it yields the tool searches around them instead."""
    def collector() -> tuple[list[dict[str, Any]], list[str]]:
        leads, notes = collect()
        found, more = expand_leads(leads, suggest=suggest)
        return found, notes + more + [f"{label}: {len(leads)} name(s) → "
                                      f"{len(found)} tool search(es)"]
    return collector


def tool_head(term: str, lead: str | None) -> str | None:
    """The tool category a term belongs to, for borrowing its CPC.

    `seedance 2.5 free video generator` → `ai video generator`. A new name has
    no CPC of its own yet; the category it would compete in does.
    """
    drop = set(re.findall(r"[a-z0-9]+", normalise(lead or "")))
    words = [w for w in re.findall(r"[a-z0-9]+", normalise(term))
             if w not in drop and w not in _FILLER]
    if not words or not is_tool_query(" ".join(words)):
        return None
    head = " ".join(words)
    if lead and not head.startswith("ai "):
        head = "ai " + head
    return head


# ---------------------------------------------------------------- checking


def rdap_registered(site: str, *, timeout: int = 15) -> dt.date | None:
    """Registration date from the registry via RDAP. None when the registry has no RDAP."""
    if _on_shared_host(site):
        return None
    request = urllib.request.Request(RDAP_URL.format(domain=site),
                                     headers={"Accept": "application/rdap+json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return parse_rdap(json.loads(response.read().decode("utf-8")))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def parse_rdap(body: dict[str, Any]) -> dt.date | None:
    for event in body.get("events", []):
        if event.get("eventAction") == "registration" and event.get("eventDate"):
            try:
                return dt.date.fromisoformat(event["eventDate"][:10])
            except ValueError:
                return None
    return None


def check(
    candidate: dict[str, Any],
    *,
    serp: Callable[[str], dict[str, Any]],
    registered: Callable[[str], dt.date | None],
    today: dt.date,
    fresh_days: int = 60,
    max_established: int = 3,
    max_fresh: int = 5,
) -> dict[str, Any]:
    """Classify page one for the candidate's check query and give a verdict.

    `held` is checked first: established sites, the maker's own pages or big
    guide sites on page one are the wall. New sites alone are not: several
    newcomers building on one new word is how new words go (the user, on
    2026-10-09), so `claimed` means "new sites are in, you can still join" and
    alerts like `open`. Only more than `max_fresh` of them count as crowded.
    """
    try:
        page = serp(candidate["check_query"])
    except Exception as exc:  # noqa: BLE001 — any failure to read is "unchecked", never "open"
        return {"verdict": "unchecked", "error": str(exc)[:300]}

    term = candidate.get("name") or candidate["term"]
    fresh, named_old, established = [], [], []
    rows_per_site: dict[str, int] = {}
    discussion = platform = 0
    seen: set[str] = set()
    for row in page.get("results", []):
        site = site_of(row.get("host", ""))
        rows_per_site[site] = rows_per_site.get(site, 0) + 1
        if not site or site in seen:
            continue
        seen.add(site)
        base = site_of(site.split(".", 1)[1]) if _on_shared_host(site) else site
        if base in _DISCUSSION:
            discussion += 1
            continue
        if base in _PLATFORM:
            platform += 1
            continue
        named = is_named_after(site, term)
        created = registered(site)
        entry = {"site": site, "position": row.get("position"),
                 "registered": created.isoformat() if created else None,
                 "named": named, "title": (row.get("title") or "")[:90]}
        if (created and (today - created).days <= fresh_days) or (named and _on_shared_host(site)):
            fresh.append(entry)
        elif named:
            named_old.append(entry)
        else:
            established.append(entry)

    total = len(page.get("results", []))
    owner = next((e["site"] for e in named_old
                  if total and rows_per_site[e["site"]] * 2 >= total), None)
    is_term = candidate.get("kind") != "title"
    # `rotowire cfb optimizer`, `nord password generator`: the search names the
    # site whose own tool it wants, and that site is on page one with it.
    # A brand leads the search (`rotowire …`, `nord …`, `programiz …`); a site on
    # a free host is a fellow builder, not the brand — `rain` in `risk of rain 2
    # save editor` once matched a competitor at rain-shift.vercel.app.
    # `font` in `font generator numbers` is not the brand behind fontgen.cool:
    # a word from the tool phrases themselves never names a provider.
    first = (re.findall(r"[a-z]+", normalise(candidate["term"])) or [""])[0]
    provider = next((e["site"] for e in named_old + established
                     if is_term and len(first) >= 4 and first not in _PHRASE_WORDS
                     and not _on_shared_host(e["site"])
                     and _TOOL_PAGE.search(e["title"])
                     and (_label(e["site"]) == first or _label(e["site"]).startswith(first))),
                    None)
    # `moab 240 tracker`: only an ambiguous tool word, and page one is the race's
    # own pages and news, not tools — people want information, not a tool.
    tool_pages = [e for e in named_old + established if _TOOL_PAGE.search(e["title"])]
    not_a_tool_search = (is_term and not _STRONG_TOOL.search(candidate["term"])
                         and (named_old or established) and not tool_pages and not fresh)
    reason = ""
    if provider:
        verdict, reason = "held", f"the search names {provider}, which already offers it"
    elif owner:
        # `elevenlabs v4`: five of seven results are the maker's own pages.
        verdict, reason = "held", f"{owner} holds {rows_per_site[owner]} of {total} results"
    elif not_a_tool_search:
        verdict, reason = "held", "page one has no tool pages: not a tool search"
    elif len(fresh) > max_fresh:
        verdict, reason = "held", f"crowded: {len(fresh)} new sites"
    elif candidate.get("kind") == "title":
        # A game's page one is full of stores, press and general wikis; what
        # stands in the way is a site made for this game, or the guide sites
        # that own every big release.
        guides = [e for e in established if e["site"] in _GUIDE_SITES]
        if named_old or len(guides) >= 2:
            verdict = "held"
        elif not _about_the_game(term, page.get("results", [])):
            # `fsh wiki` returns hormone pages: nobody searching this finds the game.
            verdict, reason = "held", "page one is not about this title"
        else:
            verdict = "claimed" if fresh else "open"
    elif len(named_old) + len(established) > max_established:
        verdict = "held"
    else:
        verdict = "claimed" if fresh else "open"
    result = {"verdict": verdict, "fresh": fresh, "named_old": named_old,
              "established": established, "discussion": discussion,
              "platform": platform, "results": total}
    if reason:
        result["reason"] = reason
    return result


# ---------------------------------------------------------------- a run


def trends_newness(term: str, *, fetch=None, geo: str = "US",
                   recent_days: int = 21, max_baseline: float = 0.1) -> bool | None:
    """Was `term` searched before its current rise? A spike on an old query is not a new word.

    `snake game google` rose 1,300% in a day and every site on its page one is
    years old: it is Google's own game, searched for a decade. The test: the
    average interest before the last `recent_days` days must be at most
    `max_baseline` of the recent peak. None when Trends could not be read.
    """
    if fetch is None:
        from .trend_api import fetch_series as fetch
    try:
        points = fetch(term, geo=geo, time_range="today 3-m")
    except (RuntimeError, urllib.error.URLError, OSError, ValueError):
        return None
    values = [p.get("value", 0) or 0 for p in points]
    if len(values) <= recent_days:
        return None
    before, recent = values[:-recent_days], values[-recent_days:]
    peak = max(recent)
    if peak <= 0:
        return None
    return (sum(before) / len(before)) <= max_baseline * peak


def _parse_when(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


_SOURCE_ORDER = ("suggest", "hf", "x-trends", "x-labs", "x-links", "steam", "trends")


def _interleave(new: list[str], terms: dict[str, Any]) -> list[str]:
    """Round-robin the new terms across sources, in source order, keeping each source's order."""
    lanes: dict[str, list[str]] = {}
    for term in new:
        lanes.setdefault(terms[term]["source"], []).append(term)
    rank = {"frontend": 0, "unknown": 1, "backend": 2}
    for lane in lanes.values():
        # Stable sorts: a new word before a new combination, a static page
        # before a model-backed one, each source's own order otherwise.
        lane.sort(key=lambda t: rank[build_kind(t)])
        lane.sort(key=lambda t: -(terms[t].get("score") or 0))
    order = [s for s in _SOURCE_ORDER if s in lanes] + [s for s in lanes if s not in _SOURCE_ORDER]
    out: list[str] = []
    while any(lanes[s] for s in order):
        for source in order:
            if lanes[source]:
                out.append(lanes[source].pop(0))
    return out


def load_state(path: Path) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"terms": {}, "rdap": {}, "runs": 0}


def _cached_registered(state: dict[str, Any],
                       lookup: Callable[[str], dt.date | None]) -> Callable[[str], dt.date | None]:
    """Remember registration dates across runs. Only found dates are kept:
    a lookup that failed once — a timeout, a registry hiccup — must not leave a
    week-old domain looking undated forever, which would read as not fresh."""
    cache = state.setdefault("rdap", {})

    def registered(site: str) -> dt.date | None:
        if not cache.get(site):
            found = lookup(site)
            if found is None:
                return None
            cache[site] = found.isoformat()
        return dt.date.fromisoformat(cache[site])
    return registered


def run_once(
    *,
    state: dict[str, Any],
    now: dt.datetime,
    collectors: list[Callable[[], tuple[list[dict[str, Any]], list[str]]]],
    serp: Callable[[str], dict[str, Any]] | None,
    registered: Callable[[str], dt.date | None],
    max_checks: int = 12,
    recheck_hours: float = 6.0,
    fresh_days: int = 60,
    max_established: int = 3,
    newness: Callable[[str], bool | None] | None = None,
    require_tool: bool = True,
    allow_titles: bool = False,
    pause_between_checks: float = 0.0,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Collect, merge into state, check what is new or still open, report.

    With `serp=None` the run only collects. New terms are checked in turn
    across sources, so one noisy source cannot spend the whole budget. A term
    from Trends or the labs' posts that looks open is also tested with
    `newness` before it may alert: a lab re-announcing `GPT-6` months after its
    launch is not a new word.
    """
    today = now.date()
    stamp = now.isoformat(timespec="seconds")
    notes: list[str] = []
    collected: list[dict[str, Any]] = []
    for collect in collectors:
        found, more = collect()
        collected.extend(found)
        notes.extend(more)
    def eligible(rec: dict[str, Any]) -> bool:
        # The current rules decide, so terms queued under older rules (game
        # titles, bare model names) do not keep spending the check budget.
        return listable(rec, allow_titles=allow_titles, require_tool=require_tool)

    if require_tool or not allow_titles:
        kept = [c for c in collected if eligible(c)]
        if len(kept) < len(collected):
            notes.append(f"{len(collected) - len(kept)} collected term(s) without a tool word dropped")

        collected = kept

    terms = state.setdefault("terms", {})
    new_terms = []
    for cand in collected:
        rec = terms.get(cand["term"])
        if rec is None:
            rec = terms[cand["term"]] = {**cand, "sources": [cand["source"]],
                                         "first_seen": stamp, "verdict": None,
                                         "last_checked": None, "alerted": False,
                                         "history": []}
            new_terms.append(cand["term"])
        elif cand["source"] not in rec["sources"]:
            rec["sources"].append(cand["source"])
        rec["last_seen"] = stamp
        rec["signal"] = cand["signal"]
        # How a term is checked follows the current collector, not the one that first saw it.
        rec.update(check_query=cand["check_query"], kind=cand["kind"],
                   name=cand.get("name") or cand["term"], lead=cand.get("lead"))

    def due(rec: dict[str, Any]) -> bool:
        if rec["verdict"] in (None, "unchecked"):
            return True
        if rec["verdict"] not in ("open", "claimed") or not rec["last_checked"]:
            return False
        age = now - dt.datetime.fromisoformat(rec["last_checked"])
        return age.total_seconds() >= recheck_hours * 3600

    queue = _interleave([t for t in new_terms if due(terms[t])], terms)
    queue += [t for t, r in terms.items()
              if t not in queue and r["verdict"] is not None and due(r) and eligible(r)]
    queue += [t for t, r in terms.items() if t not in queue and r["verdict"] is None and eligible(r)]

    checks, alerts, lost = [], [], []
    if serp is not None:
        for index, term in enumerate(queue[:max_checks]):
            if index and pause_between_checks:
                # Dozens of back-to-back searches got the user's IP a Google
                # "unusual traffic" page on 2026-10-09.
                sleeper(pause_between_checks)
            rec = terms[term]
            before = rec["verdict"]
            # Newness first for terms whose source does not guarantee it: a
            # Trends call is cheap, a page-one read risks Google's captcha.
            is_new = None
            # A first-seen completion can be an old search that moved into the
            # top ten; it gets the same newness test.
            gated = newness is not None and set(rec["sources"]) <= {"trends", "x-labs", "suggest"}
            if gated:
                is_new = newness(term)
                rec["newness"] = is_new
            if is_new is False:
                result = {"verdict": "held", "reason": "not new: searched before this rise"}
            else:
                result = check(rec, serp=serp, registered=registered, today=today,
                               fresh_days=fresh_days, max_established=max_established)
                if gated and is_new is None and result["verdict"] in ("open", "claimed"):
                    result = {**result, "verdict": "unchecked",
                              "reason": "newness not read from Trends"}
            rec.update(verdict=result["verdict"], last_checked=stamp, page_one=result)
            rec["history"].append({"at": stamp, "verdict": result["verdict"]})
            checks.append({"term": term, **result})
            if result["verdict"] in ("open", "claimed") and not rec["alerted"]:
                rec["alerted"] = True
                alerts.append(term)
            if before == "open" and result["verdict"] == "claimed":
                lost.append(term)
        skipped = max(0, len(queue) - max_checks)
        if skipped:
            notes.append(f"check budget: {skipped} term(s) left for the next run")

    alerts.sort(key=lambda t: {"frontend": 0, "unknown": 1, "backend": 2}[build_kind(t)])
    state["runs"] = state.get("runs", 0) + 1
    state["last_run"] = stamp
    return {"at": stamp, "collected": len(collected), "new_terms": new_terms,
            "checks": checks, "alerts": alerts, "claimed_since_open": lost,
            "notes": notes}


def enrich(
    state: dict[str, Any],
    terms: list[str],
    *,
    compare: Callable[[list[str]], dict[str, dict[str, float]]] | None,
    volumes: Callable[[list[str]], dict[str, dict[str, Any]]] | None,
    anchor: tuple[str, int] = ("higgsfield", 246_000),
    min_anchor_volume: int = 1_000,
) -> list[str]:
    """Size and commercial value for the terms worth a look.

    Commercial value: the term's own Ads volume and CPC if Google has them,
    and those of the tool category it belongs to, which a new term never has.

    Size: the term against an anchor of known Ads volume in one Trends request,
    ratio times the anchor's monthly searches, at this week's pace. The anchor
    is the term's own category when Ads gives it at least `min_anchor_volume`
    searches, else the fixed `anchor`. A small term against a big anchor rounds
    to zero on Trends' 0–100 scale; then the size is recorded as below what one
    index point stands for, not as a number.
    """
    notes: list[str] = []
    recs = state.get("terms", {})
    heads = {t: tool_head(t, recs[t].get("lead")) for t in terms}
    found: dict[str, dict[str, Any]] = {}
    if volumes is not None and terms:
        # Google Ads takes at most 10 words and 80 characters per keyword, and
        # one over the limit fails the whole request (seen 2026-10-09).
        asked = sorted(k for k in {*terms, *(h for h in heads.values() if h)}
                       if len(k.split()) <= 10 and len(k) <= 80)
        try:
            found = volumes(asked)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"volume/CPC: not read ({str(exc)[:80]})")
        for term in terms:
            mine = found.get(term) or {}
            head = heads[term]
            theirs = (found.get(head) or {}) if head else {}
            recs[term].update(volume=mine.get("search_volume"), cpc=mine.get("cpc"), head=head,
                              head_volume=theirs.get("search_volume"), head_cpc=theirs.get("cpc"))
    if compare is None:
        return notes
    for term in terms:
        head_volume = recs[term].get("head_volume")
        anchor_term, anchor_monthly = (
            (heads[term], head_volume) if heads[term] and head_volume and head_volume >= min_anchor_volume
            else anchor)
        try:
            scale = compare([anchor_term, term])
        except Exception as exc:  # noqa: BLE001 — a size not read is a size unknown
            notes.append(f"size: {term!r} not read ({str(exc)[:80]})")
            continue
        base = scale[anchor_term]["mean"]
        if base <= 0:
            notes.append(f"size: anchor {anchor_term!r} had no interest this week")
            continue
        recs[term]["size_anchor"] = anchor_term
        if scale[term]["mean"] < 1:
            recs[term]["size_estimate"] = None
            recs[term]["size_below"] = round(anchor_monthly / base, -1)
        else:
            recs[term]["size_estimate"] = round(scale[term]["mean"] / base * anchor_monthly, -1)
            recs[term]["size_recent"] = round(scale[term]["recent"] / base * anchor_monthly, -1)
    return notes


# ---------------------------------------------------------------- outputs


def listable(rec: dict[str, Any], *, allow_titles: bool = False, require_tool: bool = True) -> bool:
    """Whether the current rules accept a stored term, whatever rules collected it.

    Terms collected before a rule existed (a Victorinox quiz question under the
    old `maker` seed) stay in state; they are neither checked nor listed.
    """
    if rec.get("kind") == "title":
        return allow_titles
    term = rec["term"]
    return not is_noise(term) and (not require_tool or is_tool_query(term))


def summary_markdown(state: dict[str, Any], report: dict[str, Any], *,
                     allow_titles: bool = False) -> str:
    terms = state.get("terms", {})
    lines = [f"# 新词监控 {report['at']}", "",
             f"本轮收集 {report['collected']} 个，新出现 {len(report['new_terms'])} 个，"
             f"检查 {len(report['checks'])} 个。", ""]
    if report["checks"]:
        lines += ["## 本轮检查", "",
                  "| 词 | 纯前端能做 | 来源 | 新不新 | 涨幅 | 量级（本周速度折合/月） | 第一页 | 同类 CPC | 判断 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for check_row in report["checks"]:
            rec = terms[check_row["term"]]
            lines.append("| " + " | ".join(_row(check_row["term"], rec)) + " |")
        lines.append("")
    open_now = [(t, r) for t, r in terms.items() if r.get("verdict") == "open"
                and listable(r, allow_titles=allow_titles)]
    lines += ["## 空着的（第一页没有专门站）", ""]
    if open_now:
        lines += ["| 词 | 纯前端能做 | 来源 | 信号 | 首次看到 | 第一页 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        rank = {"frontend": 0, "unknown": 1, "backend": 2}
        open_now.sort(key=lambda kv: kv[1]["first_seen"], reverse=True)
        open_now.sort(key=lambda kv: rank[build_kind(kv[0])])
        for term, rec in open_now:
            p = rec.get("page_one", {})
            desc = (f"{len(p.get('established', []))} 个老站、"
                    f"{p.get('discussion', 0)} 个讨论、{p.get('platform', 0)} 个平台")
            lines.append(f"| {term} | {_BUILD_ZH[build_kind(term)]} | {'/'.join(rec['sources'])} | {rec['signal']} | "
                         f"{rec['first_seen'][:16]} | {desc} |")
    else:
        lines.append("（无）")
    if report["claimed_since_open"]:
        lines += ["", "## 刚有新站进来的（之前空着）", ""]
        for term in report["claimed_since_open"]:
            fresh = terms[term].get("page_one", {}).get("fresh", [])
            lines.append(f"- {term}: " + ", ".join(
                f"{f['site']}（{f['registered'] or '日期未知'}）" for f in fresh))
    claimed = [(t, r) for t, r in terms.items() if r.get("verdict") == "claimed"
               and listable(r, allow_titles=allow_titles)]
    if claimed:
        lines += ["", "## 已有新站在做（还能上，最近 15 个）", ""]
        for term, rec in sorted(claimed, key=lambda kv: kv[1]["last_checked"] or "", reverse=True)[:15]:
            fresh = rec.get("page_one", {}).get("fresh", [])
            lines.append(f"- {term}: " + ", ".join(
                f"{f['site']}（{f['registered'] or '日期未知'}）" for f in fresh[:3]))
    if report.get("x_trend_posts"):
        lines += ["", "## X 上的新玩法帖（值得人看）", ""]
        for post in report["x_trend_posts"][:20]:
            text = post["text"].replace("\n", " ")[:220]
            lines.append(f"- [{(post.get('when') or '')[:10]}] {text}")
    if report["notes"]:
        lines += ["", "## 没读到的 / 说明", ""] + [f"- {n}" for n in report["notes"]]
    return "\n".join(lines) + "\n"


_BUILD_ZH = {"frontend": "能", "backend": "要后端/模型", "unknown": "不确定"}
_VERDICT_ZH = {"open": "空着", "claimed": "已有新站在做", "held": "已被占", "unchecked": "没读到"}


def _row(term: str, rec: dict[str, Any]) -> list[str]:
    page = rec.get("page_one") or {}
    newness = {True: "新", False: "旧", None: "没读到"}.get(rec.get("newness"), "—") \
        if "newness" in rec else "—"
    size = rec.get("size_estimate")
    if size is not None:
        size_txt = f"~{int(size):,}" + (
            f"（近 24h ~{int(rec['size_recent']):,}）" if rec.get("size_recent") is not None else "")
    elif rec.get("size_below") is not None:
        size_txt = f"< ~{int(rec['size_below']):,}"
    else:
        size_txt = "—"
    if rec.get("size_anchor") and size_txt != "—":
        size_txt += f"，对比 {rec['size_anchor']}"
    if rec.get("volume") is not None:
        size_txt += f"；Ads {rec['volume']:,}"
    head, cpc = rec.get("head"), rec.get("head_cpc")
    cpc_txt = "—"
    if rec.get("cpc") is not None:
        cpc_txt = f"${rec['cpc']:.2f}"
    elif head:
        cpc_txt = f"{head}: " + ("—" if cpc is None else f"${cpc:.2f}")
    one = (f"{len(page.get('fresh', []))} 新站 / "
           f"{len(page.get('named_old', [])) + len(page.get('established', []))} 老站 / "
           f"{page.get('discussion', 0)} 讨论") if page.get("verdict") != "unchecked" else "没读到"
    fresh = ", ".join(f["site"] for f in page.get("fresh", [])[:2])
    if fresh:
        one += f"（{fresh}）"
    verdict = _VERDICT_ZH.get(rec.get("verdict"), "—")
    if page.get("reason"):
        verdict += f"：{page['reason']}"
    return [term, _BUILD_ZH[build_kind(term)], rec.get("source", ""), newness,
            rec.get("signal", "")[:60].replace("|", "/"),
            size_txt, one, cpc_txt, verdict]


def notify(title: str, message: str) -> None:
    """A local macOS notification. Best effort: a missing osascript is not an error."""
    safe = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
    try:
        subprocess.run(["osascript", "-e",
                        f'display notification "{safe(message)}" with title "{safe(title)}"'],
                       check=False, timeout=10, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


def _get_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _get_json_html(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))["results_html"]


def x_reader(port: int, scrolls: int = 4) -> Callable[[str], list[dict[str, Any]]]:
    """Read X posts through the user's Chrome (logged in there), deduped."""
    from .cdp import read

    def reader(url: str) -> list[dict[str, Any]]:
        rows = read(url, _X_POSTS, port=port, scrolls=scrolls, collect=True)
        seen, out = set(), []
        for row in rows:
            key = (row.get("when"), (row.get("text") or "")[:60])
            if key not in seen:
                seen.add(key)
                out.append(row)
        return out
    return reader
