"""Read Google Trends interest-over-time as exact numbers.

S0b used to be done by eye: load trends.google.com, look at the chart, write
down roughly where the line sat. That is where the 2026-09-17 batch lost its
accuracy — a dominant term in a multi-term comparison compressed the others
into single-digit integers, and `invoice template` got recorded as -45% when
the exact series says -29%. The direction survived; the magnitude did not.

Two properties make the exact read cheap:

**A year-over-year ratio is invariant to Trends' normalisation.** Trends scales
every series so its own peak is 100. That constant cancels in `(b - a) / a`, so
each term can be queried ALONE — at full 0-100 resolution — and the resulting
percentages remain comparable across terms. Magnitude matching is only needed
when comparing absolute levels between terms, which a trend screen never does.

**The same calendar point needs more than twelve months.** In a 53-week series
only the first week has a true partner 52 weeks later; averaging the first
three against the last three silently compares late September to early
September. A two-year pull makes both windows land on the same weeks.

No estimation happens here. A value that Google does not return is absent, and
`yoy()` returns None rather than inventing a denominator.
"""

from __future__ import annotations

import http.cookiejar
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

BASE = "https://trends.google.com/trends"
_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
#: Two full years, so the two comparison windows land on the same weeks.
DEFAULT_RANGE = "2024-09-01 2026-09-13"
#: Weeks averaged at each calendar point, to blunt single-week noise.
DEFAULT_WINDOW = 3
#: Google rate-limits this endpoint after a few dozen reads; backing off is
#: routine operation here, not an error path.
DEFAULT_ATTEMPTS = 4


class TrendApiError(RuntimeError):
    """Google did not return a readable series."""


class TrendRateLimited(TrendApiError):
    """Google returned 429. The read did not happen; it is not a zero."""


def _opener() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", _UA), ("Accept-Language", "en-US,en;q=0.9")]
    return opener


def http_getter(*, timeout: int = 30, attempts: int = DEFAULT_ATTEMPTS) -> Callable[[str], str]:
    """Plain HTTP from this machine, with backoff on 429.

    Trends rate-limits by IP; after a day of use this machine's IP gets 429 on
    the first request. `getter=` on each fetch function lets the caller route
    the same requests through another client, such as the user's own browser.
    """
    opener = _opener()

    def get(url: str) -> str:
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                with opener.open(url, timeout=timeout) as response:
                    return response.read().decode("utf-8")
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code != 429:
                    raise
                if attempt < attempts - 1:
                    time.sleep(8 * (attempt + 1))
        raise TrendRateLimited(f"429 after {attempts} attempts: {last}")
    return get


def _payload(text: str) -> Any:
    """Strip Google's `)]}',` anti-JSON-hijack prefix."""
    start = text.find("{")
    if start < 0:
        raise TrendApiError("response contained no JSON object")
    return json.loads(text[start:])


def fetch_series(
    term: str,
    *,
    geo: str = "US",
    time_range: str = DEFAULT_RANGE,
    timeout: int = 30,
    attempts: int = DEFAULT_ATTEMPTS,
    getter: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """Return `[{"date", "value"}, ...]` weekly points for one term.

    Raises `TrendRateLimited` once the backoff is exhausted. Callers must treat
    that as "not read" and never as an absence of interest.
    """
    get = getter or http_getter(timeout=timeout, attempts=attempts)

    get(f"{BASE}/?geo={urllib.parse.quote(geo)}")  # seed the consent cookies

    request = {
        "comparisonItem": [{"keyword": term, "geo": geo, "time": time_range}],
        "category": 0,
        "property": "",
    }
    quoted = urllib.parse.quote(json.dumps(request, separators=(",", ":")))
    explore = _payload(get(f"{BASE}/api/explore?hl=en-US&tz=0&req={quoted}"))

    widgets = [w for w in explore.get("widgets", []) if w.get("id") == "TIMESERIES"]
    if not widgets:
        raise TrendApiError(f"no timeseries widget for {term!r}")
    widget = widgets[0]

    req = urllib.parse.quote(json.dumps(widget["request"], separators=(",", ":")))
    token = urllib.parse.quote(widget["token"])
    data = _payload(get(f"{BASE}/api/widgetdata/multiline?hl=en-US&tz=0&req={req}&token={token}"))

    points = data.get("default", {}).get("timelineData", [])
    if not points:
        raise TrendApiError(f"empty series for {term!r}")
    return [
        {"date": p["formattedAxisTime"], "value": p["value"][0]}
        for p in points
        if p.get("value")
    ]


def yoy(
    series: list[dict[str, Any]],
    *,
    window: int = DEFAULT_WINDOW,
    years_back: int = 1,
) -> dict[str, Any] | None:
    """Compare the last `window` weeks against the same weeks `years_back` ago.

    Returns None when the series is too short to place both windows on the same
    calendar point — a shortfall is reported, never papered over by shifting one
    window to where the data happens to reach.
    """
    offset = 52 * years_back
    tail = list(range(len(series) - window, len(series)))
    head = [i - offset for i in tail]
    if not tail or head[0] < 0:
        return None

    before = [series[i]["value"] for i in head]
    after = [series[i]["value"] for i in tail]
    mean_before = sum(before) / len(before)
    mean_after = sum(after) / len(after)
    return {
        "earlier_window": f'{series[head[0]]["date"]}..{series[head[-1]]["date"]}',
        "later_window": f'{series[tail[0]]["date"]}..{series[tail[-1]]["date"]}',
        "earlier": round(mean_before, 1),
        "later": round(mean_after, 1),
        "earlier_weeks": before,
        "later_weeks": after,
        "peak": max(p["value"] for p in series),
        # A zero baseline has no meaningful ratio; say so instead of dividing.
        "pct_change": None if mean_before == 0 else round((mean_after - mean_before) / mean_before * 100),
    }

def fetch_rising_queries(
    term: str,
    *,
    geo: str = "US",
    time_range: str = DEFAULT_RANGE,
    timeout: int = 30,
    attempts: int = DEFAULT_ATTEMPTS,
    getter: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """Return Google's own RISING related queries for a term.

    This is the one part of Trends that answers "what is new" rather than "how
    has this moved". Google computes the growth itself and flags anything above
    5000% as `Breakout`, which is a list of emerging things rather than a
    ranking of established ones.

    It is worth having precisely because the rest of this project's screening
    keeps landing on saturated ground: fifteen directions checked, fifteen
    already held by five to ten incumbents, several by firms whose business is
    enumerating every calculator that can exist. Such a firm cannot enumerate a
    thing that did not exist last quarter.

    The value is a percentage, or the string `Breakout`. A breakout is not a
    number and is not converted into one — it means growth beyond the scale,
    and inventing a figure for it would be the same error as writing 0 for a
    metric the provider did not report.
    """
    get = getter or http_getter(timeout=timeout, attempts=attempts)

    get(f"{BASE}/?geo={urllib.parse.quote(geo)}")

    request = {
        "comparisonItem": [{"keyword": term, "geo": geo, "time": time_range}],
        "category": 0,
        "property": "",
    }
    quoted = urllib.parse.quote(json.dumps(request, separators=(",", ":")))
    explore = _payload(get(f"{BASE}/api/explore?hl=en-US&tz=0&req={quoted}"))

    widgets = [w for w in explore.get("widgets", [])
               if w.get("id", "").startswith("RELATED_QUERIES")]
    if not widgets:
        raise TrendApiError(f"no related-queries widget for {term!r}")
    widget = widgets[0]

    req = urllib.parse.quote(json.dumps(widget["request"], separators=(",", ":")))
    token = urllib.parse.quote(widget["token"])
    data = _payload(get(
        f"{BASE}/api/widgetdata/relatedsearches?hl=en-US&tz=0&req={req}&token={token}"))

    ranked = data.get("default", {}).get("rankedList", [])
    # rankedList[0] is TOP (established), rankedList[1] is RISING (emerging).
    if len(ranked) < 2:
        return []
    out = []
    for entry in ranked[1].get("rankedKeyword", []):
        raw = entry.get("formattedValue", "")
        out.append({
            "query": entry.get("query", ""),
            "growth": raw,
            "breakout": raw.strip().lower() == "breakout",
            # None rather than a fabricated number when Google says Breakout.
            "growth_pct": entry.get("value") if not raw.strip().lower() == "breakout" else None,
        })
    return out


def compare_terms(
    terms: list[str],
    *,
    geo: str = "US",
    time_range: str = "now 7-d",
    timeout: int = 30,
    attempts: int = DEFAULT_ATTEMPTS,
    getter: Callable[[str], str] | None = None,
) -> dict[str, dict[str, float]]:
    """Up to five terms on one Trends scale: mean over the range and over the last 24 points.

    Only terms in the same request share a scale, which is what makes a ratio
    against an anchor term of known volume meaningful.
    """
    if not 1 <= len(terms) <= 5:
        raise TrendApiError("Trends compares one to five terms at a time")
    get = getter or http_getter(timeout=timeout, attempts=attempts)

    get(f"{BASE}/?geo={urllib.parse.quote(geo)}")
    request = {"comparisonItem": [{"keyword": t, "geo": geo, "time": time_range} for t in terms],
               "category": 0, "property": ""}
    quoted = urllib.parse.quote(json.dumps(request, separators=(",", ":")))
    explore = _payload(get(f"{BASE}/api/explore?hl=en-US&tz=0&req={quoted}"))
    widgets = [w for w in explore.get("widgets", []) if w.get("id") == "TIMESERIES"]
    if not widgets:
        raise TrendApiError(f"no timeseries widget for {terms!r}")
    req = urllib.parse.quote(json.dumps(widgets[0]["request"], separators=(",", ":")))
    token = urllib.parse.quote(widgets[0]["token"])
    data = _payload(get(f"{BASE}/api/widgetdata/multiline?hl=en-US&tz=0&req={req}&token={token}"))
    points = [p for p in data.get("default", {}).get("timelineData", []) if p.get("value")]
    if not points:
        raise TrendApiError(f"empty series for {terms!r}")
    recent = points[-24:]
    return {term: {"mean": sum(p["value"][i] for p in points) / len(points),
                   "recent": sum(p["value"][i] for p in recent) / len(recent)}
            for i, term in enumerate(terms)}


_FETCH_JS = """(async () => {
  const r = await fetch(%s, {credentials: 'include'});
  return {status: r.status, text: await r.text()};
})()"""


def browser_getter(
    evaluate: Callable[..., Any],
    *,
    attempts: int = DEFAULT_ATTEMPTS,
    sleeper: Callable[[float], None] = time.sleep,
) -> Callable[[str], str]:
    """Make Trends requests from a page on trends.google.com in the user's browser.

    `evaluate(js, await_promise=True)` runs in that page (see
    `cdp.PageSession`). The request carries the browser's cookies and leaves
    from its IP, so it is not caught by the rate limit this machine runs into.
    A 429 there is still a 429: backed off, then raised as TrendRateLimited.
    """
    def get(url: str) -> str:
        for attempt in range(attempts):
            result = evaluate(_FETCH_JS % json.dumps(url), await_promise=True) or {}
            status = result.get("status", 0)
            if status == 429:
                if attempt < attempts - 1:
                    sleeper(8 * (attempt + 1))
                continue
            if status >= 400 or status == 0:
                raise TrendApiError(f"HTTP {status} from {url[:80]}")
            return result.get("text", "")
        raise TrendRateLimited(f"429 after {attempts} attempts through the browser")
    return get
