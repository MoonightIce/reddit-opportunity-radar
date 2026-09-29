"""Read what a working site already built, instead of guessing what to build.

Seventeen directions were screened by invention over three days — pick a
category, expand it, check whether anyone got there first — and all seventeen
were already held. The method that finally produced something useful inverted
that: take a site whose traffic already proves its choices, and read its own
page inventory and its own ranking keywords.

Two reads, both cheap:

**Sitemap** — free, no credentials. A site's `sitemap.xml` lists every page it
decided was worth building, and the slug is usually the keyword. veed.io
exposes 1,034 `/tools/` pages this way, 924 of them three levels deep.

**Ranked keywords** — DataForSEO Labs, about $0.0005 per result. This is the
better half, because a slug is what a site *aimed* at while ranked keywords are
what it *hit*, with position and volume attached. veed.io holds a top-ten spot
on 14,482 US keywords, and reading them surfaced things no slug suggested: it
ranks #4 for `webcam test` (90,500/mo) and #3 for `hashtags` (60,500/mo),
neither of which has anything to do with video editing. Big sites plant
high-volume side utilities as traffic doors, and that is invisible from the
outside until you look at what they actually rank for.

A warning this module cannot enforce, learned by being wrong twice: **do not
screen these candidates on Keyword Difficulty.** KD scores backlink strength,
and the SERPs here are crowded by many small purpose-built sites rather than by
a few authoritative ones — so KD reads 3 for `headphone test` while page one
holds eight dedicated tools including an exact-match domain. Low KD on a simple
utility is a warning that everyone already built it, not an opening.
"""

from __future__ import annotations

import gzip
import json
import re
import urllib.error
import urllib.request
from collections import Counter
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
RANKED_KEYWORDS_ENDPOINT = (
    "https://api.dataforseo.com/v3/dataforseo_labs/google/ranked_keywords/live"
)
#: Sub-sitemaps to follow from an index. A large site's index can hold hundreds.
DEFAULT_SITEMAP_BUDGET = 8
#: `/en-US/`, `/pt-br/` and friends — mirrors of pages already counted once.
_LOCALE = re.compile(r"/[a-z]{2}(-[a-zA-Z]{2})?/")
_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")


class CompetitorScanError(RuntimeError):
    """The site could not be read. It is not a site with no pages."""


def _fetch(url: str, timeout: int = 25) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise CompetitorScanError(f"{url} returned HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise CompetitorScanError(f"could not reach {url}: {exc.reason}") from exc
    if url.endswith(".gz") or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", "ignore")


def sitemap_urls(domain: str, *, budget: int = DEFAULT_SITEMAP_BUDGET,
                 fetcher=_fetch) -> list[str]:
    """Every URL a site publishes, following its sitemap index one level down.

    `robots.txt` is consulted first because that is where a site declares its
    sitemap; `/sitemap.xml` is only a fallback, and several large sites do not
    serve it there.
    """
    locations: list[str] = []
    try:
        for line in fetcher(f"https://{domain}/robots.txt").splitlines():
            if line.lower().startswith("sitemap"):
                locations.append(line.split(":", 1)[1].strip())
    except CompetitorScanError:
        pass
    if not locations:
        locations = [f"https://{domain}/sitemap.xml"]

    remaining = [budget]

    def walk(url: str) -> list[str]:
        text = fetcher(url)
        found = _LOC.findall(text)
        if "<sitemapindex" not in text:
            return found
        out: list[str] = []
        for child in found:
            if remaining[0] <= 0:
                break
            remaining[0] -= 1
            try:
                out += walk(child)
            except CompetitorScanError:
                continue
        return out

    urls: list[str] = []
    for location in locations[:2]:
        try:
            urls += walk(location)
        except CompetitorScanError:
            continue
    if not urls:
        raise CompetitorScanError(f"no sitemap URLs found for {domain}")
    return urls


def page_inventory(urls: list[str], *, drop_locales: bool = True) -> dict[str, Any]:
    """Group a site's URLs into the sections and depths it actually built.

    Locale mirrors are dropped by default: they inflate every count without
    adding a page type. veed.io's sitemap is 17,957 URLs and roughly fifteen
    of those languages are the same pages again.
    """
    kept = [u for u in urls if not (drop_locales and _LOCALE.search(u))]
    sections: Counter[str] = Counter()
    depths: Counter[int] = Counter()
    for url in kept:
        parts = [p for p in url.split("//", 1)[-1].split("/")[1:] if p]
        sections[parts[0] if parts else "(root)"] += 1
        depths[len(parts)] += 1
    return {
        "urls_total": len(urls),
        "urls_kept": len(kept),
        "sections": dict(sections.most_common()),
        "depths": dict(sorted(depths.items())),
    }


def slug_keywords(urls: list[str], section: str, *, max_words: int = 6) -> list[str]:
    """Turn the last path segment of a section's pages into candidate keywords.

    This is the *aim* of a page, not its result. `ranked_keywords` is the
    stronger read where credentials allow it.
    """
    out: dict[str, None] = {}
    for url in urls:
        if f"/{section}/" not in url or _LOCALE.search(url):
            continue
        parts = [p for p in url.split("//", 1)[-1].split("/")[1:] if p]
        if len(parts) < 2:
            continue
        slug = parts[-1]
        if re.search(r"\.(html?|php|xml|json)$", slug) or len(slug) < 3:
            continue
        keyword = slug.replace("-", " ").replace("_", " ").strip().lower()
        if 2 <= len(keyword.split()) <= max_words:
            out.setdefault(keyword, None)
    return list(out)


def ranked_keywords(
    domain: str,
    *,
    login: str,
    password: str,
    location_code: int = 2840,
    language_code: str = "en",
    limit: int = 100,
    max_rank: int = 10,
    poster=None,
) -> dict[str, Any]:
    """What a domain actually ranks for, with position, volume and CPC.

    Ordered by volume so the first page of results is the site's biggest wins
    rather than its longest tail. `max_rank` keeps it to positions that receive
    real traffic — a keyword a site ranks 74th for says nothing about whether
    the page works.
    """
    from .metrics_api import _post  # local import: keeps sitemap use credential-free

    payload = [{
        "target": domain,
        "location_code": location_code,
        "language_code": language_code,
        "limit": limit,
        "order_by": ["keyword_data.keyword_info.search_volume,desc"],
        "filters": [["ranked_serp_element.serp_item.rank_absolute", "<=", max_rank]],
    }]
    post = poster or (lambda p: _post(p, login, password,
                                      endpoint=RANKED_KEYWORDS_ENDPOINT))
    body = post(payload)
    task = (body.get("tasks") or [{}])[0]
    if task.get("status_code") != 20000:
        raise CompetitorScanError(
            f"DataForSEO task {task.get('status_code')}: "
            f"{task.get('status_message', 'no message')}")
    result = (task.get("result") or [{}])[0]

    rows = []
    for item in result.get("items") or []:
        data = item.get("keyword_data") or {}
        info = data.get("keyword_info") or {}
        serp = (item.get("ranked_serp_element") or {}).get("serp_item") or {}
        rows.append({
            "keyword": data.get("keyword"),
            "search_volume": info.get("search_volume"),
            "cpc": info.get("cpc"),
            "competition": info.get("competition"),
            "rank": serp.get("rank_absolute"),
            "url": serp.get("url"),
        })
    return {
        "domain": domain,
        "keywords": rows,
        # total_count is the whole footprint; len(rows) is only what was paid for.
        "total_ranked": result.get("total_count"),
        "returned": len(rows),
        "cost_usd": round(float(body.get("cost") or 0.0), 6),
    }


def shared_pages(inventories: dict[str, list[str]], *, min_sites: int = 2) -> list[dict[str, Any]]:
    """Keywords more than one site thought worth a page.

    Two sites independently building the same page type is weak corroboration
    that the page earns its traffic. It is not evidence that a newcomer can win
    it — usually the opposite.
    """
    seen: Counter[str] = Counter()
    where: dict[str, list[str]] = {}
    for site, keywords in inventories.items():
        for keyword in set(keywords):
            seen[keyword] += 1
            where.setdefault(keyword, []).append(site)
    return sorted(
        ({"keyword": k, "sites": sorted(where[k]), "n_sites": n}
         for k, n in seen.items() if n >= min_sites),
        key=lambda r: (-r["n_sites"], r["keyword"]),
    )
