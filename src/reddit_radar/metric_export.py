"""The CSV contract between a metric source and S2.

Two sources now write it — a Google Keyword Planner export and the DataForSEO
Google Ads endpoint — and a third will eventually want to.  Keeping the shape
in one place is what stops them drifting apart and quietly changing what S2
reads.

The contract is deliberately the shape `keyword import` already accepted, so
no metric source gets to alter the stage that applies the frozen rules.

Two columns carry observations S2 ignores, and they are here on purpose:
`Volume Range` keeps a banded volume that could not honestly become a number,
and `Competition` keeps the ad-auction signal that must never be written into
the Keyword Difficulty column.  Discarding either would lose a real reading;
promoting either would invent one.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

#: Column order S2 reads. The first five are its required input; the last two
#: are preserved observations it ignores.
CANONICAL_FIELDS = [
    "Keyword", "Intent", "Volume", "Keyword Difficulty", "CPC",
    "Volume Range", "Competition",
]


def canonical_row(
    keyword: str,
    *,
    volume: int | None = None,
    kd: float | None = None,
    cpc: float | None = None,
    volume_range: str | None = None,
    competition: str = "",
    intent: str = "",
) -> dict[str, str]:
    """One row, with every absent metric rendered as an empty cell.

    An empty cell is what `keyword_import._metric` turns into an explicit
    unavailable metric. It is never a zero, and a zero must never be written
    here to stand in for a gap.
    """
    return {
        "Keyword": keyword,
        "Intent": intent,
        "Volume": "" if volume is None else str(volume),
        "Keyword Difficulty": "" if kd is None else f"{kd:g}",
        "CPC": "" if cpc is None else f"{cpc:.2f}",
        "Volume Range": volume_range or "",
        "Competition": competition,
    }


def write_canonical_csv(rows: list[dict[str, str]], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CANONICAL_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def build_kd_worklist(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Order the rows still missing KD by how much a KD lookup is worth.

    Volume and CPC now arrive in bulk and cheaply, while KD does not, so KD is
    the scarce input and the order in which it is spent matters.  `volume x
    cpc` is the same commercial-value ordering kdroi uses, minus the divisor
    that is precisely what is missing.
    """
    worklist = [
        {
            "keyword": row["Keyword"],
            "volume": int(row["Volume"]),
            "cpc": float(row["CPC"]),
            "commercial_value": round(int(row["Volume"]) * float(row["CPC"]), 2),
        }
        for row in rows
        if row["Volume"] and row["CPC"] and not row["Keyword Difficulty"]
    ]
    worklist.sort(key=lambda item: (-item["commercial_value"], item["keyword"]))
    for position, item in enumerate(worklist, start=1):
        item["lookup_order"] = position
    return worklist
