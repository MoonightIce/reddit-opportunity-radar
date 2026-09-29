"""Fetch search volume and CPC from DataForSEO's Google Ads endpoint.

Why this exists, stated plainly because the record was wrong: on 2026-09-07
this project tested five keyword-metric routes and concluded the metrics were
*structurally* unobtainable.  All five were consumer web UIs — Semrush, Ahrefs,
WordStream, keywordtool.io, Ubersuggest — so all five were paywalls and
CAPTCHAs.  No API was tested.  The data is a paid product, but the price is a
rounding error: one request covers up to 1000 keywords at a flat fee, so a
436-keyword batch is a single call.

This module reaches the network.  That is consistent with `trend_api.py`, which
already does, and it does not weaken the chain's actual invariant: the stages
that *apply the frozen rules* stay offline.  This one only fetches, and writes
the same CSV a human's Keyword Planner export converts to, so S2 cannot tell
the two apart and neither source gets to influence the rules.

Three things it refuses to do, each matching `keyword_planner.py`:

1. **`competition_index` is not Keyword Difficulty.**  DataForSEO returns a
   0-100 `competition_index` straight from the ad auction.  KD is organic
   ranking difficulty, whose real source `docs/keyword-selection-standard.md`
   section J puts at authority-site suppression.  The ad auction cannot see
   that, so the column is carried as `Competition` and never as KD.

2. **A null `search_volume` is not zero.**  Google reports no volume for some
   keywords.  Writing 0 would pass a `>= min_search_volume` check as a
   *failure* rather than a gap, quietly turning "unknown" into "too small".
   It is left empty, and S2 records it as unavailable.

3. **A failed request is not an empty result.**  Rate limiting and auth
   failures raise, rather than returning zero rows that would read downstream
   as "these keywords have no data".
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

from .metric_export import canonical_row

ENDPOINT = "https://api.dataforseo.com/v3/keywords_data/google_ads/search_volume/live"

#: The endpoint's own ceiling. Cost is flat per request, so filling the batch
#: is what makes a lookup cheap — 1000 keywords cost the same as one.
MAX_KEYWORDS_PER_REQUEST = 1000
#: DataForSEO allows 12 requests/minute on Google Ads Live endpoints.
MIN_SECONDS_BETWEEN_REQUESTS = 5.0
#: 2840 is the United States.
DEFAULT_LOCATION_CODE = 2840
DEFAULT_LANGUAGE_CODE = "en"


class MetricsApiError(RuntimeError):
    """The lookup did not happen. It is not a result of zero."""


class MetricsApiConfigError(ValueError):
    """Credentials are missing or unusable."""


class MetricsRateLimited(MetricsApiError):
    """DataForSEO refused the request for rate. Nothing was read."""


def require_credentials(environ: dict[str, str] | None = None) -> tuple[str, str]:
    """Read the login pair from the environment.

    Kept out of files and out of arguments so a password never lands in a
    shell history, a receipt, or a committed artifact.
    """
    env = environ if environ is not None else os.environ
    login = env.get("DATAFORSEO_LOGIN", "").strip()
    password = env.get("DATAFORSEO_PASSWORD", "").strip()
    if not login or not password:
        raise MetricsApiConfigError(
            "Set DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD before fetching metrics. "
            "Both come from the DataForSEO dashboard; registration needs no card "
            "and grants $1 of credit."
        )
    return login, password


def _post(payload: list[dict[str, Any]], login: str, password: str, timeout: int = 60,
          endpoint: str = ENDPOINT) -> dict[str, Any]:
    token = base64.b64encode(f"{login}:{password}".encode()).decode()
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise MetricsApiConfigError("DataForSEO rejected the credentials (401)") from exc
        if exc.code == 429:
            raise MetricsRateLimited("DataForSEO returned 429; no keywords were read") from exc
        raise MetricsApiError(f"DataForSEO returned HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise MetricsApiError(f"could not reach DataForSEO: {exc.reason}") from exc

    status = body.get("status_code")
    if status != 20000:
        raise MetricsApiError(
            f"DataForSEO status {status}: {body.get('status_message', 'no message')}"
        )
    return body


def _chunks(keywords: list[str], size: int) -> list[list[str]]:
    return [keywords[at : at + size] for at in range(0, len(keywords), size)]


def fetch_search_volume(
    keywords: list[str],
    *,
    login: str,
    password: str,
    location_code: int = DEFAULT_LOCATION_CODE,
    language_code: str = DEFAULT_LANGUAGE_CODE,
    date_from: str | None = None,
    poster=None,
    sleeper=time.sleep,
) -> dict[str, Any]:
    """Look up every keyword, batching to the endpoint's 1000-per-request limit.

    `date_from` ("yyyy-mm-dd") widens the monthly history. Without it the API
    returns 12 months, whose newest and oldest months differ — so no month has
    a partner exactly a year earlier and no year-over-year can be computed.
    Roughly two years is the smallest window that puts both ends on the same
    calendar month, the same constraint `trend_api` documents for Trends.

    `poster` and `sleeper` are injected so the batching, the gap handling and
    the cost accounting can be tested without reaching the network.
    """
    cleaned = []
    seen: set[str] = set()
    for keyword in keywords:
        term = keyword.strip()
        folded = term.casefold()
        if not term or folded in seen:
            continue
        seen.add(folded)
        cleaned.append(term)
    if not cleaned:
        raise MetricsApiError("no keywords to look up")

    post = poster or (lambda payload: _post(payload, login, password))
    results: dict[str, dict[str, Any]] = {}
    total_cost = 0.0
    requests_made = 0

    batches = _chunks(cleaned, MAX_KEYWORDS_PER_REQUEST)
    for position, batch in enumerate(batches):
        if position:
            sleeper(MIN_SECONDS_BETWEEN_REQUESTS)
        task: dict[str, Any] = {
            "keywords": batch,
            "location_code": location_code,
            "language_code": language_code,
        }
        if date_from:
            task["date_from"] = date_from
        body = post([task])
        requests_made += 1
        total_cost += float(body.get("cost") or 0.0)
        tasks = body.get("tasks") or []
        if not tasks:
            raise MetricsApiError("DataForSEO returned no tasks")
        for task in tasks:
            if task.get("status_code") != 20000:
                raise MetricsApiError(
                    f"DataForSEO task {task.get('status_code')}: "
                    f"{task.get('status_message', 'no message')}"
                )
            for item in task.get("result") or []:
                term = str(item.get("keyword", "")).strip()
                if term:
                    results[term.casefold()] = item

    return {
        "results": results,
        "requested": cleaned,
        "cost_usd": round(total_cost, 6),
        "requests_made": requests_made,
        "location_code": location_code,
        "language_code": language_code,
        "date_from": date_from,
    }


def monthly_series(results: dict[str, dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Pull out `monthly_searches`, which is the only absolute-volume history here.

    A single averaged `search_volume` cannot answer whether demand moved; it is
    one number. The monthly array carries `{year, month, search_volume}` per
    month, so a real year-over-year comparison can be computed in searches
    rather than in Google Trends' share of search. Dropping it, as an earlier
    version of this module did, threw away the reason for making the call.
    """
    out: dict[str, list[dict[str, Any]]] = {}
    for folded, item in results.items():
        months = item.get("monthly_searches") or []
        out[folded] = [
            {"year": m.get("year"), "month": m.get("month"),
             "search_volume": m.get("search_volume")}
            for m in months
            if m.get("year") and m.get("month")
        ]
    return out


def year_over_year(months: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Compare the newest month against the same month a year earlier.

    Returns None when the series does not reach back a full year, rather than
    comparing whatever two points happen to exist — the same rule `trend_api.yoy`
    follows, for the same reason.
    """
    usable = [m for m in months if m.get("search_volume") is not None]
    if len(usable) < 2:
        return None
    usable.sort(key=lambda m: (m["year"], m["month"]))
    latest = usable[-1]
    prior = next(
        (m for m in usable
         if m["year"] == latest["year"] - 1 and m["month"] == latest["month"]),
        None,
    )
    if prior is None or not prior["search_volume"]:
        return None
    return {
        "earlier": f'{prior["year"]}-{prior["month"]:02d}',
        "later": f'{latest["year"]}-{latest["month"]:02d}',
        "earlier_volume": prior["search_volume"],
        "later_volume": latest["search_volume"],
        "pct_change": round(
            (latest["search_volume"] - prior["search_volume"])
            / prior["search_volume"] * 100
        ),
    }


def rows_from_results(
    requested: list[str],
    results: dict[str, dict[str, Any]],
    *,
    kd_lookup: dict[str, float] | None = None,
    intent: str = "",
) -> tuple[list[dict[str, str]], list[str]]:
    """Turn the API's items into canonical rows, and name what came back empty.

    Returns `(rows, no_data)`. A keyword the provider answered with a null
    volume lands in `no_data` *and* keeps a row, because "Google has no volume
    for this" is itself an observation worth carrying forward.
    """
    kd_lookup = kd_lookup or {}
    rows: list[dict[str, str]] = []
    no_data: list[str] = []

    for term in requested:
        item = results.get(term.casefold())
        if item is None:
            no_data.append(term)
            rows.append(canonical_row(term, intent=intent))
            continue
        volume = item.get("search_volume")
        if volume is None:
            no_data.append(term)
        cpc = item.get("cpc")
        if cpc is None:
            # Falling back to the low top-of-page bid keeps a commercial
            # signal where Google reported no modelled CPC. It is a bid, not
            # a cost, which is what the Keyword Planner path carries too.
            cpc = item.get("low_top_of_page_bid")
        competition = item.get("competition")
        rows.append(canonical_row(
            term,
            volume=None if volume is None else int(volume),
            kd=kd_lookup.get(term.casefold()),
            cpc=None if cpc is None else float(cpc),
            competition="" if competition is None else str(competition),
            intent=intent,
        ))
    return rows, no_data


LABS_KD_ENDPOINT = ("https://api.dataforseo.com/v3/dataforseo_labs/google/"
                    "bulk_keyword_difficulty/live")
#: The Labs difficulty endpoint's own ceiling.
MAX_KD_PER_REQUEST = 1000


def fetch_keyword_difficulty(
    keywords: list[str],
    *,
    login: str,
    password: str,
    location_code: int = DEFAULT_LOCATION_CODE,
    language_code: str = DEFAULT_LANGUAGE_CODE,
    poster=None,
) -> dict[str, Any]:
    """Fetch organic Keyword Difficulty, which the Google Ads endpoint has not got.

    KD is the one metric the ad auction cannot see: `competition_index` measures
    how many advertisers bid, while KD measures how hard the organic incumbents
    are to displace. This project's standard puts KD's real source at
    authority-site suppression, so it has to come from a backlink-aware provider
    rather than from Google Ads.

    **A returned 0 is treated as missing, not as a measurement.** The endpoint
    emits `keyword_difficulty: 0` with no flag distinguishing a genuine zero
    from an absent one — verified 2026-09-22 against the raw payload, which
    carries no other field. And 0 is the most dangerous possible default here:
    it sails through a `max_kd <= 29` check as the easiest word in existence,
    manufacturing exactly the false positive `metric_value.py` was written to
    prevent.

    The evidence that 0 means "no data" is in the data itself: `perler beads`
    (90,500/mo, nine competing pattern tools on page one) returns 0 while the
    narrower `perler bead pattern maker` returns 31. The broader, more
    contested term cannot be the easier one.

    The raw zeros are not discarded — they are named in `zeros_treated_as_missing`
    so the reinterpretation stays visible and reversible.
    """
    cleaned, seen = [], set()
    for kw in keywords:
        term = kw.strip()
        if term and term.casefold() not in seen:
            seen.add(term.casefold())
            cleaned.append(term)
    if not cleaned:
        raise MetricsApiError("no keywords to look up")

    post = poster or (lambda payload: _post(payload, login, password,
                                            endpoint=LABS_KD_ENDPOINT))
    out: dict[str, float | None] = {}
    zeros: list[str] = []
    cost = 0.0
    for batch in _chunks(cleaned, MAX_KD_PER_REQUEST):
        body = post([{"keywords": batch, "location_code": location_code,
                      "language_code": language_code}])
        cost += float(body.get("cost") or 0.0)
        for task in body.get("tasks") or []:
            if task.get("status_code") != 20000:
                raise MetricsApiError(
                    f"DataForSEO task {task.get('status_code')}: "
                    f"{task.get('status_message', 'no message')}")
            # Labs nests the keywords one level deeper than the Ads endpoint:
            # result is a single container carrying an `items` array, not the
            # keyword rows themselves. Reading `result` directly yields nothing
            # and silently produces an empty KD column.
            for container in task.get("result") or []:
                for item in container.get("items") or []:
                    term = str(item.get("keyword", "")).strip()
                    if not term:
                        continue
                    value = item.get("keyword_difficulty")
                    if value == 0:
                        zeros.append(term)
                        out[term.casefold()] = None
                    else:
                        out[term.casefold()] = value
    return {"difficulty": out, "zeros_treated_as_missing": sorted(zeros),
            "cost_usd": round(cost, 6)}
