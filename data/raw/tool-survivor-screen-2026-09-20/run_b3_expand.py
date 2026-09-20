#!/usr/bin/env python3
"""Expand the one group that survived, and ask which kind of live data grows.

The 20-term probe falsified three of its four hypotheses. Only B3 — answers
that change in real time — held: 3 terms, 6 readings across two windows, all
positive, median +36%, beating the non-tool controls' +16%.

Three terms cannot carry a screening rule, and one of them (`gas prices`,
+235%) is plausibly an oil-price event rather than a structural trend. This
run tests whether the group holds at n=15, and splits it by sub-type, because
"live data" spans things with very different refresh rates and very different
commercial value.

`exchange rate` is re-measured as an anchor: if it does not come back near
+36%, the window moved and nothing here is comparable to the prior run.

A note on the prior batch's own controls: `movie showtimes` (+29%) and
`flight tickets` (+23%) sat in its *non-tool* group, but both are live-data
queries. Part of what that batch read as "non-tool searches are growing" may
have been this same effect.
"""

import json
import pathlib
import sys
import time

sys.path.insert(0, "/Users/admin/Documents/Github/reddit-opportunity-radar")

from src.reddit_radar.trend_api import (  # noqa: E402
    TrendApiError,
    TrendRateLimited,
    fetch_series,
    yoy,
)

OUT = pathlib.Path(__file__).parent / "b3-expand.json"
PAUSE = 7.0

TERMS = [
    ("anchor", "exchange rate"),               # replicates +36% from the prior run
    # Money that moves daily, and where being wrong costs real money
    ("finance", "mortgage rates"),
    ("finance", "gold price"),
    ("finance", "cd rates"),
    ("finance", "bitcoin price"),
    ("finance", "savings account rates"),
    # Physical conditions, refreshed hourly, intensely local
    ("weather_env", "weather forecast"),
    ("weather_env", "pollen count"),
    ("weather_env", "air quality"),
    ("weather_env", "uv index"),
    # Is the thing working / open / passable right now
    ("status", "power outage map"),
    ("status", "store hours"),
    ("status", "traffic conditions"),
    # What is this asset worth today
    ("valuation", "used car value"),
    ("valuation", "home value"),
    ("valuation", "rent prices"),
]


def main():
    results = []
    for position, (group, term) in enumerate(TERMS):
        if position:
            time.sleep(PAUSE)
        row = {"group": group, "term": term}
        try:
            series = fetch_series(term)
            row["weeks"] = len(series)
            for years in (1, 2):
                measured = yoy(series, years_back=years)
                row[f"yoy_{years}y"] = None if measured is None else measured["pct_change"]
                if measured and years == 1:
                    row["windows"] = [measured["earlier_window"], measured["later_window"]]
                    row["levels"] = [measured["earlier"], measured["later"]]
        except TrendRateLimited as exc:
            row["error"] = f"rate_limited: {exc}"
        except TrendApiError as exc:
            row["error"] = f"unreadable: {exc}"
        except Exception as exc:  # noqa: BLE001
            row["error"] = f"{type(exc).__name__}: {exc}"

        results.append(row)
        flag = row.get("error") or f"{row.get('yoy_2y')}% -> {row.get('yoy_1y')}%"
        print(f"[{position + 1:>2}/{len(TERMS)}] {group:<12} {term:<24} {flag}", flush=True)
        OUT.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")

    read = [r for r in results if r.get("yoy_1y") is not None]
    print(f"\nread {len(read)}/{len(results)}")
    live = [r for r in read if r["group"] != "anchor"]
    for group in sorted({r["group"] for r in live}):
        rows = [r for r in live if r["group"] == group]
        values = sorted(r["yoy_1y"] for r in rows)
        median = values[len(values) // 2]
        print(f"  {group:<12} n={len(values)} median {median:+d}%  "
              f"fell {sum(1 for v in values if v < 0)}/{len(values)}")
    if live:
        allv = sorted(r["yoy_1y"] for r in live)
        print(f"\n  B3 overall   n={len(allv)} median {allv[len(allv) // 2]:+d}%  "
              f"fell {sum(1 for v in allv if v < 0)}/{len(allv)}")
        print(f"  (prior run: n=3 median +36%, fell 0/3; controls +16%)")


if __name__ == "__main__":
    main()
