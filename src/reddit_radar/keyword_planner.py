"""Convert a Google Keyword Planner export into the CSV S2 already accepts.

Why this exists: on 2026-09-07 this project tested five keyword-metric routes,
all of them consumer web UIs, and concluded the metrics were *structurally*
unobtainable.  They are not.  Keyword Planner is free, has no daily cap, and
accepts a whole batch in one upload — the constraint was never price, it was
that nobody had looked past the paywalled UIs.

This module does the format work only.  It reaches no network, applies no
rules, and makes no judgements; `keyword import` still owns the frozen
thresholds and the ranking.

Three refusals are deliberate, and each one is the honest half of a tempting
shortcut:

1. **Competition (indexed value) is not Keyword Difficulty.**  Keyword Planner
   ships a 0-100 `Competition (indexed value)` column that looks exactly like
   KD and is not.  It measures how many advertisers bid on the term in the ad
   auction; KD measures how hard the organic page-one incumbents are to
   displace.  `docs/keyword-selection-standard.md` section J puts KD's real
   source at authority-site suppression, which the ad auction cannot see.
   Mapping one onto the other would manufacture a number no provider reported,
   which is exactly what `metric_value.py` exists to prevent.  So KD is left
   empty and S2 records it as an explicit gap.

2. **A volume range is not a volume.**  Without active ad spend Keyword Planner
   reports `1K - 10K` rather than a figure, and 1,300 and 9,400 land in the
   same band.  Taking the midpoint would invent precision the export does not
   contain, so a range becomes an unavailable metric — with the range string
   preserved in the report, because the observation is real even though the
   number is not.  To get exact figures, use the Forecast view with a max CPC
   bid of $99 and read the Impressions column, or run any live campaign.

3. **Top-of-page bid is not CPC.**  It is what advertisers bid to sit above the
   organic results, which is a fair proxy for a keyword's commercial value and
   is what the methodology actually wants CPC for — but it is a different
   measurement, and the report says so rather than quietly relabelling it.

The useful consequence of refusal 1: volume and CPC now arrive in bulk for
free, while KD stays scarce.  So the converter also emits a KD worklist ordered
by volume x cpc, which is the right order to spend a limited number of KD
lookups in.  That inverts the old flow, where a Semrush lookup was spent on
every candidate to obtain all three metrics at once.
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .metric_export import build_kd_worklist, canonical_row, write_canonical_csv

SCHEMA_VERSION = "reddit-opportunity-radar.keyword-planner-conversion/v1"

# Keyword Planner's own headers, plus the ones its localised and legacy exports
# use.  Everything is matched casefolded and stripped.
COLUMN_ALIASES = {
    "keyword": "keyword",
    "keyword (by relevance)": "keyword",
    "search term": "keyword",
    "avg. monthly searches": "volume",
    "avg monthly searches": "volume",
    "average monthly searches": "volume",
    "searches": "volume",
    "top of page bid (low range)": "bid_low",
    "top of page bid (high range)": "bid_high",
    "competition": "competition",
    "competition (indexed value)": "competition_index",
    "currency": "currency",
}
REQUIRED = ("keyword", "volume")

# `1K - 10K`, `10K – 100K`, `100 - 1K`, with either hyphen or en dash.
_RANGE = re.compile(r"^\s*([\d.,]+\s*[KMB]?)\s*[-–—]\s*([\d.,]+\s*[KMB]?)\s*$", re.I)
_MISSING = {"", "-", "--", "—", "n/a", "na", "null", "none", "0"}
_SUFFIX = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


class KeywordPlannerError(ValueError):
    """Raised when an export cannot be read as a Keyword Planner export."""


def _decode(raw: bytes) -> str:
    """Keyword Planner exports are UTF-16 far more often than anyone expects."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
        # A mis-decoded UTF-16 file reads as UTF-8 studded with NULs.
        if "\x00" not in text:
            return text
    raise KeywordPlannerError("could not decode export as UTF-8 or UTF-16")


def _rows(text: str) -> list[list[str]]:
    """Split on whichever delimiter the export actually used.

    Google names the file .csv and then writes tabs, so the extension is not
    evidence. Pick the delimiter that yields more columns on the header line.
    """
    sample = text[:8192]
    delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _find_header(rows: Sequence[Sequence[str]]) -> tuple[int, dict[str, int]]:
    """Skip the export's preamble and return the real header's position.

    Exports open with a title line such as `Keyword Stats 2026-09-20 at
    10:23:45`, sometimes followed by blanks, before the column names.
    """
    for position, row in enumerate(rows[:10]):
        index: dict[str, int] = {}
        for column, raw in enumerate(row):
            key = COLUMN_ALIASES.get(raw.strip().casefold())
            if key and key not in index:
                index[key] = column
        if all(column in index for column in REQUIRED):
            return position, index
    raise KeywordPlannerError(
        "no Keyword Planner header found in the first 10 lines; expected a row "
        "carrying 'Keyword' and 'Avg. monthly searches'"
    )


def _cell(row: Sequence[str], index: Mapping[str, int], key: str) -> str:
    position = index.get(key)
    if position is None or position >= len(row):
        return ""
    return row[position].strip()


def _scale(token: str) -> float | None:
    token = token.strip().replace(",", "")
    if not token:
        return None
    multiplier = 1
    if token[-1].lower() in _SUFFIX:
        multiplier = _SUFFIX[token[-1].lower()]
        token = token[:-1]
    try:
        return float(token) * multiplier
    except ValueError:
        return None


def _volume(raw: str) -> tuple[int | None, str | None]:
    """Return (exact volume, range description). Exactly one is ever set."""
    if raw.casefold() in _MISSING:
        return None, None
    match = _RANGE.match(raw)
    if match:
        low, high = _scale(match.group(1)), _scale(match.group(2))
        if low is None or high is None:
            return None, raw
        return None, f"{int(low)}-{int(high)}"
    cleaned = raw.replace(",", "").replace(" ", "")
    try:
        return int(float(cleaned)), None
    except ValueError:
        return None, raw


def _bid(raw: str) -> float | None:
    if raw.casefold() in _MISSING:
        return None
    cleaned = re.sub(r"[^\d.]", "", raw)
    try:
        return float(cleaned)
    except ValueError:
        return None


def load_kd_sidecar(path: Path) -> dict[str, float]:
    """Read a `keyword,kd` CSV from whatever source could supply KD.

    Keyword Planner cannot, so KD arrives separately — from a Semrush free-tier
    lookup, or from the SERP authority read that section J defines as KD's real
    meaning. Either way it is a different observation and is kept as its own
    input rather than being folded into the export.
    """
    raw = Path(path).read_bytes()
    rows = _rows(_decode(raw))
    if not rows:
        raise KeywordPlannerError(f"kd file is empty: {path}")
    header = [cell.strip().casefold() for cell in rows[0]]
    try:
        kw_at = header.index("keyword")
    except ValueError as exc:
        raise KeywordPlannerError(f"kd file needs a 'keyword' column: {path}") from exc
    kd_at = next(
        (i for i, name in enumerate(header) if name in ("kd", "keyword difficulty", "difficulty")),
        None,
    )
    if kd_at is None:
        raise KeywordPlannerError(f"kd file needs a 'kd' column: {path}")

    out: dict[str, float] = {}
    for line, row in enumerate(rows[1:], start=2):
        if kw_at >= len(row) or not row[kw_at].strip():
            continue
        cell = row[kd_at].strip() if kd_at < len(row) else ""
        if cell.casefold() in _MISSING - {"0"}:
            continue
        try:
            value = float(cell.replace("%", ""))
        except ValueError as exc:
            raise KeywordPlannerError(f"{path.name}:{line} kd is not a number: {cell!r}") from exc
        if not 0 <= value <= 100:
            raise KeywordPlannerError(f"{path.name}:{line} kd must be 0..100, got {value}")
        out[row[kw_at].strip().casefold()] = value
    return out


def convert_planner_export(
    export_path: Path,
    output_dir: Path,
    *,
    seed_id: str,
    kd_path: Path | None = None,
    bid: str = "low",
    intent: str | None = None,
    converted_at: str | None = None,
) -> dict[str, Any]:
    """Write `<output_dir>/<seed_id>.csv` in the shape `keyword import` reads."""
    export_path = Path(export_path)
    output_dir = Path(output_dir)
    if bid not in ("low", "high"):
        raise KeywordPlannerError("bid must be 'low' or 'high'")
    if not export_path.is_file():
        raise KeywordPlannerError(f"export not found: {export_path}")

    rows = _rows(_decode(export_path.read_bytes()))
    header_at, index = _find_header(rows)
    bid_key = "bid_low" if bid == "low" else "bid_high"
    if bid_key not in index:
        bid_key = "bid_high" if bid_key == "bid_low" else "bid_low"
    kd_lookup = load_kd_sidecar(kd_path) if kd_path else {}

    out_rows: list[dict[str, Any]] = []
    ranged: list[dict[str, str]] = []
    seen: set[str] = set()
    duplicates = 0

    for line, row in enumerate(rows[header_at + 1 :], start=header_at + 2):
        if not any(cell.strip() for cell in row):
            continue
        keyword = _cell(row, index, "keyword")
        if not keyword:
            continue
        folded = keyword.casefold()
        if folded in seen:
            duplicates += 1
            continue
        seen.add(folded)

        exact, span = _volume(_cell(row, index, "volume"))
        if span:
            ranged.append({"keyword": keyword, "range": span})
        cpc = _bid(_cell(row, index, bid_key))
        kd = kd_lookup.get(folded)
        out_rows.append(canonical_row(
            keyword,
            volume=exact,
            kd=kd,
            cpc=cpc,
            volume_range=span,
            competition=_cell(row, index, "competition"),
            intent=intent or "",
        ))

    if not out_rows:
        raise KeywordPlannerError(f"export has no keyword rows: {export_path.name}")

    target = write_canonical_csv(out_rows, output_dir / f"{seed_id}.csv")

    # KD is now the scarce input, so say which rows deserve one.
    worklist = build_kd_worklist(out_rows)

    report = {
        "schema_version": SCHEMA_VERSION,
        "converted_at": converted_at or _dt.datetime.now(_dt.timezone.utc)
        .replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "seed_id": seed_id,
        "source": {
            "file": export_path.name,
            "provider": "google_keyword_planner",
            "header_line": header_at + 1,
        },
        "counts": {
            "rows_written": len(out_rows),
            "duplicates_dropped": duplicates,
            "volume_exact": sum(1 for row in out_rows if row["Volume"]),
            "volume_ranged": len(ranged),
            "cpc_present": sum(1 for row in out_rows if row["CPC"]),
            "kd_supplied": sum(1 for row in out_rows if row["Keyword Difficulty"]),
            "kd_missing": sum(1 for row in out_rows if not row["Keyword Difficulty"]),
        },
        "measurement_notes": {
            "cpc": f"Top of page bid ({bid} range) — an advertiser bid, not an "
                   f"observed cost per click. Kept because it is the commercial-value "
                   f"signal the method wants CPC for, but it is a different measurement.",
            "kd": "Keyword Planner reports no organic difficulty. Its "
                  "'Competition (indexed value)' is ad-auction competition and is "
                  "deliberately NOT mapped to KD.",
            "volume_ranges": "Ranged volumes are recorded as unavailable rather than "
                             "reduced to a midpoint. Use Forecast with a $99 max CPC bid, "
                             "or any live campaign, to obtain exact figures.",
        },
        "ranged_volumes": ranged,
        "kd_worklist": worklist,
        "output": {"csv": target.name, "kd_worklist_size": len(worklist)},
    }
    (output_dir / f"{seed_id}-conversion.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report
