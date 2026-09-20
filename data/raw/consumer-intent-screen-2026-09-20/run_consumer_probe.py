#!/usr/bin/env python3
"""Does the growth in consumer intent survive into a form you could build?

`direction-screen-2026-09-18` found 7 non-tool consumer controls all rising,
median +16%, against a tool category down 27%. That is the only evidence
pointing anywhere, and it has a weakness nobody has tested: those 7 were picked
as *controls*, chosen because they were expected to be stable. A sample chosen
for expected stability is exactly the kind that produced this session's two
falsified hypotheses.

So this batch is built to be able to come back negative.

The decision it serves is not "is consumer search growing" in the abstract. It
is whether there is a *buildable, monetisable* form inside it. The obvious form
is affiliate review content — `best X` — and that form has a specific reason to
be dying that a plain product noun does not: an AI Overview answers `best X`
on the results page, and the click never happens.

The design is therefore a controlled pair. G1 and G2 are the SAME products with
only the intent changed. If `best coffee maker` falls while `coffee maker`
rises, the +16% does not transfer to the thing you would build, and it is not
a grouping I cut by intuition — it is one variable.

PREDICTIONS, recorded before the data is seen, because the last two rounds
reached a conclusion first and then found a small sample that agreed:

  G1 best_x        DOWN   — AI Overviews absorb the comparison, click dies
  G2 product_noun  UP     — replicates the prior batch's controls
  G3 how_to        DOWN   — an LLM answers these better than a page does
  G4 near_me       UP     — must be local and current; a model cannot serve it

If G1 falls while G2 rises, affiliate review content is not the answer either.
If G1 rises too, it is the strongest candidate form found so far.

Three terms replicate published figures as anchors: running shoes (+55%),
air fryer (+16%), dentist near me (+3%).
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

OUT = pathlib.Path(__file__).parent / "consumer-probe.json"
PAUSE = 8.0  # ~37 Trends reads already made this session; pace up.

PREDICTIONS = {
    "G1_best_x": "DOWN",
    "G2_product_noun": "UP",
    "G3_how_to": "DOWN",
    "G4_near_me": "UP",
}

TERMS = [
    # G1 and G2 are the same five products. Only the intent differs.
    ("G1_best_x", "best running shoes"),
    ("G1_best_x", "best air fryer"),
    ("G1_best_x", "best coffee maker"),
    ("G1_best_x", "best mattress"),
    ("G1_best_x", "best vacuum"),
    ("G2_product_noun", "running shoes"),      # replicates +55%
    ("G2_product_noun", "air fryer"),          # replicates +16%
    ("G2_product_noun", "coffee maker"),       # replicates +15/16%
    ("G2_product_noun", "mattress"),
    ("G2_product_noun", "vacuum cleaner"),
    # Instructional: the thing a model answers in one turn
    ("G3_how_to", "how to tie a tie"),
    ("G3_how_to", "how to remove a stain"),
    ("G3_how_to", "how to change a tire"),
    ("G3_how_to", "how to cook rice"),
    ("G3_how_to", "how to unclog a drain"),
    # Local service: needs to be here and open
    ("G4_near_me", "dentist near me"),         # replicates +3%
    ("G4_near_me", "plumber near me"),
    ("G4_near_me", "car wash near me"),
    ("G4_near_me", "urgent care near me"),
    ("G4_near_me", "gym near me"),
]


def main():
    OUT.write_text(json.dumps(
        {"predictions": PREDICTIONS, "recorded_before_run": True, "results": []},
        indent=2, ensure_ascii=False) + "\n")

    results = []
    for position, (group, term) in enumerate(TERMS):
        if position:
            time.sleep(PAUSE)
        row = {"group": group, "term": term}
        try:
            series = fetch_series(term)
            row["weeks"] = len(series)
            # Weekly points retained this time; the last batch's failure to keep
            # them is why it cannot be independently re-verified.
            row["weekly_points"] = series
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
        print(f"[{position + 1:>2}/{len(TERMS)}] {group:<16} {term:<24} {flag}", flush=True)
        OUT.write_text(json.dumps(
            {"predictions": PREDICTIONS, "recorded_before_run": True, "results": results},
            indent=2, ensure_ascii=False) + "\n")

    read = [r for r in results if r.get("yoy_1y") is not None]
    print(f"\nread {len(read)}/{len(results)}")
    for group, predicted in PREDICTIONS.items():
        rows = [r for r in read if r["group"] == group]
        if not rows:
            print(f"  {group:<16} no readable terms")
            continue
        values = sorted(r["yoy_1y"] for r in rows)
        median = values[len(values) // 2]
        actual = "UP" if median > 0 else "DOWN"
        verdict = "predicted" if actual == predicted else "WRONG"
        print(f"  {group:<16} n={len(values)} median {median:+d}%  "
              f"fell {sum(1 for v in values if v < 0)}/{len(values)}  "
              f"[{predicted} -> {actual}: {verdict}]")

    # The controlled pair, product by product.
    print("\n  same product, intent changed:")
    for product in ("running shoes", "air fryer", "coffee maker", "mattress", "vacuum"):
        plain = next((r for r in read if r["term"] in (product, product + " cleaner")), None)
        best = next((r for r in read if r["term"] == "best " + product), None)
        if plain and best:
            print(f"    {product:<16} plain {plain['yoy_1y']:+4d}%   "
                  f"best {best['yoy_1y']:+4d}%   gap {best['yoy_1y'] - plain['yoy_1y']:+d}")


if __name__ == "__main__":
    main()
