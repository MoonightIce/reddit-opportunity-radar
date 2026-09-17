"""S2: import Semrush exports, apply the frozen rules, rank by kdroi.

The plan published in S1 froze the thresholds; this stage may only *apply*
them.  It never re-reads or recomputes rules, and it reaches no network — a
CSV that a human exported from Semrush is the only input.

Ranking is produced independently of any pass/fail gate: the method's
primary question is "which keyword first", and that is an ordering, not a
verdict.
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .discovery_plan import (
    _bytes_digest,
    _digest,
    _pretty_json,
    _publish_staging_directory,
)
from .keyword_plan import SCHEMA_VERSION as PLAN_SCHEMA_VERSION
from .metric_value import (
    MetricValue,
    MetricValueError,
    kdroi,
    parse_metric_value,
    rank_by_kdroi,
    satisfies,
)

SCHEMA_VERSION = "reddit-opportunity-radar.keyword-ranking/v1"
MANIFEST_SCHEMA_VERSION = "reddit-opportunity-radar.keyword-ranking-manifest/v1"

COLUMN_ALIASES = {
    "keyword": "keyword",
    "volume": "volume",
    "search volume": "volume",
    "keyword difficulty": "kd",
    "kd": "kd",
    "kd %": "kd",
    "cpc": "cpc",
    "cpc (usd)": "cpc",
    "intent": "intent",
}
REQUIRED_COLUMNS = ("keyword", "volume", "kd", "cpc")
_MISSING = {"", "-", "--", "n/a", "na", "不可用", "null", "none"}
_INTENT_SPLIT = re.compile(r"[,;/]| and ")


class KeywordImportError(ValueError):
    """Raised when an export cannot be reconciled with the frozen plan."""


def _read_plan(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    plan_path = run_dir / "keyword-plan.json"
    manifest_path = run_dir / "manifest.json"
    for path in (plan_path, manifest_path):
        if not path.is_file():
            raise KeywordImportError(f"run-dir is not a keyword plan stage: missing {path.name}")
    import json

    plan = json.loads(plan_path.read_text("utf-8"))
    manifest = json.loads(manifest_path.read_text("utf-8"))
    if plan.get("schema_version") != PLAN_SCHEMA_VERSION:
        raise KeywordImportError("run-dir does not hold a supported keyword plan")
    if manifest.get("waiting_for") != "semrush_export":
        raise KeywordImportError(
            f"run-dir is not waiting for a semrush export (waiting_for={manifest.get('waiting_for')!r})"
        )
    expected = _digest({k: v for k, v in plan.items() if k != "plan_digest"})
    if plan.get("plan_digest") != expected:
        raise KeywordImportError("keyword plan digest does not match its content")
    if manifest.get("rules_digest") != plan.get("rules_digest"):
        raise KeywordImportError("manifest and plan disagree on rules_digest")
    return plan, manifest


def _normalize_header(row: Sequence[str]) -> dict[str, int]:
    index: dict[str, int] = {}
    for position, raw in enumerate(row):
        key = COLUMN_ALIASES.get(raw.strip().casefold())
        if key and key not in index:
            index[key] = position
    missing = [column for column in REQUIRED_COLUMNS if column not in index]
    if missing:
        raise KeywordImportError(
            f"export is missing required column(s): {missing}; found {list(row)}"
        )
    return index


def _cell(row: Sequence[str], index: dict[str, int], key: str) -> str:
    position = index.get(key)
    if position is None or position >= len(row):
        return ""
    return row[position].strip()


def _metric(raw: str, label: str, *, kind: str, source: str) -> MetricValue:
    """A blank or n/a cell becomes an explicit gap, never a zero."""
    if raw.casefold() in _MISSING:
        return parse_metric_value(
            {"value": None, "unavailable_reason": f"{source} 导出中该列为空或标记不可用"},
            label, kind=kind,
        )
    cleaned = raw.replace(",", "").replace("$", "").replace("%", "").strip()
    try:
        number = float(cleaned)
    except ValueError as exc:
        raise KeywordImportError(f"{label} is not a number: {raw!r}") from exc
    if kind == "int":
        if number != int(number):
            raise KeywordImportError(f"{label} must be a whole number: {raw!r}")
        number = int(number)
    return parse_metric_value({"value": number}, label, kind=kind)


def _intents(raw: str) -> list[str]:
    if not raw:
        return []
    return sorted({part.strip().casefold() for part in _INTENT_SPLIT.split(raw) if part.strip()})


def _evaluate(
    keyword: str,
    volume: MetricValue,
    kd: MetricValue,
    cpc: MetricValue,
    intents: list[str],
    rules: Mapping[str, Any],
) -> list[str]:
    """Return the reasons this keyword is filtered out; empty means it survives."""
    reasons: list[str] = []
    if not satisfies(volume, ">=", rules["min_search_volume"]):
        reasons.append("below_min_search_volume" if volume.available else "volume_unavailable")
    if not satisfies(kd, "<=", rules["max_kd"]):
        reasons.append("above_max_kd" if kd.available else "kd_unavailable")
    if not satisfies(cpc, ">=", rules["min_cpc"]):
        reasons.append("below_min_cpc" if cpc.available else "cpc_unavailable")
    excluded = set(rules["excluded_intents"])
    # Mirrors the Semrush filter: unchecking an intent drops keywords whose
    # every intent was unchecked, not those that merely also carry it.
    if intents and set(intents) <= excluded:
        reasons.append("excluded_intent")
    folded = keyword.casefold()
    if any(pattern in folded for pattern in rules["exclude_patterns"]):
        reasons.append("matched_exclude_pattern")
    return reasons


def import_semrush_exports(
    run_dir: Path,
    export_paths: Sequence[Path],
    output_dir: Path,
    *,
    imported_at: str | None = None,
) -> dict[str, Any]:
    """Apply the frozen rules to exported rows and publish a ranked artifact."""
    run_dir = Path(run_dir)
    plan, prior_manifest = _read_plan(run_dir)
    rules = plan["rules"]
    known_seeds = {spec["seed_id"] for spec in plan["seed_specs"]}

    if not export_paths:
        raise KeywordImportError("provide at least one Semrush export")

    survivors: list[dict[str, Any]] = []
    rejected: dict[str, int] = {}
    rejected_rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    sources: list[dict[str, Any]] = []
    total_rows = 0
    duplicates = 0

    for export_path in export_paths:
        path = Path(export_path)
        if not path.is_file():
            raise KeywordImportError(f"export not found: {path}")
        seed_id = path.stem
        if seed_id not in known_seeds:
            raise KeywordImportError(
                f"export {path.name} does not match any seed in the plan; "
                f"name each export <seed_id>.csv as the template instructs"
            )
        raw = path.read_bytes()
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")))
        try:
            header = next(reader)
        except StopIteration as exc:
            raise KeywordImportError(f"export {path.name} is empty") from exc
        index = _normalize_header(header)

        rows_in_file = 0
        for line, row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in row):
                continue
            rows_in_file += 1
            total_rows += 1
            keyword = _cell(row, index, "keyword")
            if not keyword:
                raise KeywordImportError(f"{path.name}:{line} has an empty Keyword")
            folded = keyword.casefold()
            if folded in seen:
                duplicates += 1
                continue
            seen.add(folded)

            label = f"{path.name}:{line}"
            try:
                volume = _metric(_cell(row, index, "volume"), f"{label} volume", kind="int", source="Semrush")
                kd = _metric(_cell(row, index, "kd"), f"{label} kd", kind="kd", source="Semrush")
                cpc = _metric(_cell(row, index, "cpc"), f"{label} cpc", kind="number", source="Semrush")
            except MetricValueError as exc:
                raise KeywordImportError(str(exc)) from exc

            intents = _intents(_cell(row, index, "intent"))
            reasons = _evaluate(keyword, volume, kd, cpc, intents, rules)
            if reasons:
                for reason in reasons:
                    rejected[reason] = rejected.get(reason, 0) + 1
                # Keep the row, not just the tally: a lever can only be proposed
                # for a keyword you can still name, and its metrics say which
                # lever is even applicable.
                rejected_rows.append({
                    "keyword": keyword,
                    "seed_id": seed_id,
                    "volume": volume.value,
                    "keyword_difficulty": kd.value,
                    "cpc": cpc.value,
                    "cpc_currency": rules["cpc_currency"],
                    "intents": intents,
                    "reasons": reasons,
                })
                continue

            survivors.append({
                "keyword": keyword,
                "seed_id": seed_id,
                "volume": volume.value,
                "keyword_difficulty": kd.value,
                "cpc": cpc.value,
                "cpc_currency": rules["cpc_currency"],
                "intents": intents,
                "kdroi": kdroi(volume, cpc, kd),
            })

        sources.append({
            "seed_id": seed_id,
            "file": path.name,
            "sha256": _bytes_digest(raw),
            "rows": rows_in_file,
            "intent_column_present": "intent" in index,
        })

    ranked = rank_by_kdroi(survivors)
    shortlist = ranked[: rules["shortlist_size"]]
    timestamp = imported_at or _dt.datetime.now(_dt.timezone.utc).astimezone().replace(
        microsecond=0
    ).isoformat()

    ranking: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": "keyword_ranking",
        "batch_id": plan["batch_id"],
        "plan_digest": plan["plan_digest"],
        "rules_digest": plan["rules_digest"],
        "prior_stage_manifest_digest": prior_manifest["manifest_digest"],
        "imported_at": timestamp,
        "rank_formula": rules["rank_formula"],
        "sources": sources,
        "counts": {
            "rows_read": total_rows,
            "duplicates_dropped": duplicates,
            "survivors": len(ranked),
            "shortlisted": len(shortlist),
            "uncomputable_kdroi": sum(1 for row in ranked if row["kdroi"] is None),
        },
        "rejected_by_reason": dict(sorted(rejected.items())),
        "rejected_keywords": sorted(rejected_rows, key=lambda row: row["keyword"]),
        "ranked_keywords": ranked,
    }
    ranking["ranking_digest"] = _digest(
        {k: v for k, v in ranking.items() if k != "ranking_digest"}
    )
    return _publish(ranking, shortlist, Path(output_dir))


def _publish(
    ranking: Mapping[str, Any], shortlist: Sequence[Mapping[str, Any]], target: Path
) -> dict[str, Any]:
    if target.exists():
        raise KeywordImportError(f"output directory already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(target.parent)))
    try:
        artifacts: dict[str, Any] = {}
        payloads = (
            ("ranked-keywords.json", dict(ranking)),
            ("rejected-keywords.json", {
                "schema_version": SCHEMA_VERSION,
                "batch_id": ranking["batch_id"],
                "plan_digest": ranking["plan_digest"],
                "rules_digest": ranking["rules_digest"],
                "ranking_digest": ranking["ranking_digest"],
                "rejected_by_reason": dict(ranking["rejected_by_reason"]),
                "keywords": list(ranking["rejected_keywords"]),
            }),
            ("shortlist.json", {
                "schema_version": SCHEMA_VERSION,
                "batch_id": ranking["batch_id"],
                "plan_digest": ranking["plan_digest"],
                "rules_digest": ranking["rules_digest"],
                "ranking_digest": ranking["ranking_digest"],
                "keywords": list(shortlist),
            }),
        )
        for name, payload in payloads:
            data = _pretty_json(payload)
            (staging / name).write_bytes(data)
            artifacts[name] = {
                "path": name,
                "mime": "application/json",
                "size": len(data),
                "sha256": _bytes_digest(data),
            }
        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "batch_id": ranking["batch_id"],
            "stage": "keyword_ranking",
            "state": "waiting_for_serp_verification",
            "waiting_for": "serp_verification",
            "generated_at": ranking["imported_at"],
            "started_at": ranking["imported_at"],
            "finished_at": ranking["imported_at"],
            "plan_digest": ranking["plan_digest"],
            "rules_digest": ranking["rules_digest"],
            "prior_stage_manifest_digest": ranking["prior_stage_manifest_digest"],
            "ranking_digest": ranking["ranking_digest"],
            "counts": dict(ranking["counts"]),
            "rejected_by_reason": dict(ranking["rejected_by_reason"]),
            "adapter_versions": {"keyword_import": SCHEMA_VERSION},
            "output_artifacts": artifacts,
            "artifacts": artifacts,
            "files": sorted([*artifacts, "manifest.json"]),
            "limitations": [
                "offline import only; no network request was made",
                "thresholds were frozen in the plan stage and are applied, never recomputed",
                "ranking is independent of any pass/fail gate",
                "an unavailable metric fails its threshold and is never read as zero",
            ],
        }
        manifest["manifest_digest"] = _digest(manifest)
        (staging / "manifest.json").write_bytes(_pretty_json(manifest))
        _publish_staging_directory(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest
