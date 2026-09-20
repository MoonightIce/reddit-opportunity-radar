#!/usr/bin/env python3
"""Test one hypothesis: what separates a surviving tool from a dying one.

`direction-screen-2026-09-18` established that online tools are a declining
category (13 of 15 down, median -27%) while non-tool controls all rose. It
found two exceptions — `unit converter` +31%, `password generator` +27% — and
explicitly declined to theorise from two samples.

The hypothesis under test: **a tool dies when an LLM can produce its output
well, and survives when an LLM cannot be trusted with the output.** Documents
and prose are exactly what a chatbot makes; secrets, exact arithmetic, live
data and file conversions are exactly what it cannot be trusted with.

So the groups split on substitutability, not on tool-ness. If B holds while A
falls, the screen gains a real discriminator. If B falls too, the form itself
is finished and the answer is "do not build a tool" — either way decisive.

Three terms replicate figures the prior batch published, to check this runner
against numbers someone else already measured.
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

OUT = pathlib.Path(__file__).parent / "trend-probe.json"
PAUSE = 7.0  # Trends rate-limits after a few dozen reads; pacing is routine.

TERMS = [
    # LLM writes this well -> predict decline
    ("A_llm_substitutable", "cover letter template"),
    ("A_llm_substitutable", "resume template"),
    ("A_llm_substitutable", "paraphrasing tool"),
    ("A_llm_substitutable", "grammar checker"),
    ("A_llm_substitutable", "business plan template"),
    # Secrets / entropy — you do not paste these into a chatbot
    ("B1_secrets", "password generator"),        # replicates +27%
    ("B1_secrets", "random number generator"),
    ("B1_secrets", "qr code generator"),
    # Exact computation — LLM arithmetic is not trusted
    ("B2_exact", "unit converter"),              # replicates +31%
    ("B2_exact", "percentage calculator"),
    ("B2_exact", "bmi calculator"),
    # Live or authoritative data — the model's copy is stale by construction
    ("B3_live_data", "flight status"),
    ("B3_live_data", "exchange rate"),
    ("B3_live_data", "gas prices"),
    # File operations — the model cannot hand you the file
    ("B4_file_ops", "pdf to word"),
    ("B4_file_ops", "image compressor"),
    ("B4_file_ops", "video converter"),
    # Non-tool controls
    ("C_control", "coffee maker"),               # replicates +16%
    ("C_control", "air fryer"),
    ("C_control", "running shoes"),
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
            row["peak"] = max(p["value"] for p in series)
            for years in (1, 2):
                measured = yoy(series, years_back=years)
                key = f"yoy_{years}y"
                row[key] = None if measured is None else measured["pct_change"]
                if measured and years == 1:
                    row["windows"] = [measured["earlier_window"], measured["later_window"]]
                    row["levels"] = [measured["earlier"], measured["later"]]
        except TrendRateLimited as exc:
            # Not read is not zero. Record the gap and keep going.
            row["error"] = f"rate_limited: {exc}"
        except TrendApiError as exc:
            row["error"] = f"unreadable: {exc}"
        except Exception as exc:  # noqa: BLE001
            row["error"] = f"{type(exc).__name__}: {exc}"

        results.append(row)
        flag = row.get("error") or f"{row.get('yoy_1y')}%"
        print(f"[{position + 1:>2}/{len(TERMS)}] {group:<22} {term:<26} {flag}", flush=True)
        OUT.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")

    read = [r for r in results if r.get("yoy_1y") is not None]
    print(f"\nread {len(read)}/{len(results)} terms")
    for group in sorted({r["group"] for r in results}):
        rows = [r for r in read if r["group"] == group]
        if not rows:
            print(f"{group:<22} no readable terms")
            continue
        values = sorted(r["yoy_1y"] for r in rows)
        median = values[len(values) // 2]
        fell = sum(1 for v in values if v < 0)
        print(f"{group:<22} n={len(values):<3} median {median:+d}%   fell {fell}/{len(values)}")


if __name__ == "__main__":
    main()
