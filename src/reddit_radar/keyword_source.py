"""S0: where the words come from.

《陷阱》第五节 is blunt about seed-word guessing — 「有时要靠碰运气」 — and names
the systematic alternative: 「去搜集很多别的网站能够拿到搜索流量的词，去重后，
一个一个按上面的方法去查」. 《第2步》 does the same shape with Google's own
autocomplete: 40 suggestions collected, deduped to 27 keywords.

Both are: gather from several sources, dedupe, then verify each. This stage is
that gather-and-dedupe step. It invents no keyword and fetches nothing; it
consumes receipts a human or skill collected and emits a candidate list whose
every entry can be traced back to where it came from.

Autocomplete costs nothing, which matters when a Semrush plan caps the
variation list at ten rows.
"""

from __future__ import annotations

import datetime as _dt
import json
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

SCHEMA_VERSION = "reddit-opportunity-radar.keyword-candidates/v1"
MANIFEST_SCHEMA_VERSION = "reddit-opportunity-radar.keyword-candidates-manifest/v1"
RECEIPT_SCHEMA_VERSION = "reddit-opportunity-radar.keyword-source-receipt/v1"

# Every source must say how the words were obtained; the kind drives what
# `source_ref` has to be, so provenance is never a free-text shrug.
SOURCE_KINDS = {
    "competitor_organic": "竞品域名的自然排名词（如 Semrush Organic Research 导出）",
    "autocomplete": "搜索引擎自动补全建议（《第2步》的免费词源）",
    "people_also_ask": "搜索结果页的相关问题",
    "manual": "人工整理或从其它渠道获得的清单",
}
_BATCH_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_WS = re.compile(r"\s+")


class KeywordSourceError(ValueError):
    """Raised when a source receipt cannot be trusted as provenance."""


def _text(value: Any, label: str, *, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip():
        raise KeywordSourceError(f"{label} must be a non-empty string")
    cleaned = _WS.sub(" ", value.strip())
    if len(cleaned) > limit:
        raise KeywordSourceError(f"{label} exceeds {limit} characters")
    return cleaned


def _actor(value: Any, label: str) -> dict[str, str]:
    if not isinstance(value, Mapping) or set(value) != {"actor_type", "actor_id"}:
        raise KeywordSourceError(f"{label} must be {{actor_type, actor_id}}")
    return {
        "actor_type": _text(value["actor_type"], f"{label}.actor_type", limit=40),
        "actor_id": _text(value["actor_id"], f"{label}.actor_id", limit=80),
    }


def normalize(keyword: str) -> str:
    """Dedupe key. Case and internal whitespace are not distinctions."""
    return _WS.sub(" ", keyword.strip()).casefold()


def _validate_source(entry: Any, index: int) -> dict[str, Any]:
    label = f"sources[{index}]"
    if not isinstance(entry, Mapping):
        raise KeywordSourceError(f"{label} must be an object")
    expected = {"source_kind", "source_ref", "provider", "collected_at", "keywords"}
    if set(entry) != expected:
        missing = sorted(expected - set(entry))
        extra = sorted(set(entry) - expected)
        raise KeywordSourceError(f"{label} keys are invalid (missing={missing} unexpected={extra})")

    kind = _text(entry["source_kind"], f"{label}.source_kind", limit=40)
    if kind not in SOURCE_KINDS:
        raise KeywordSourceError(f"{label}.source_kind must be one of {sorted(SOURCE_KINDS)}")

    ref = _text(entry["source_ref"], f"{label}.source_ref")
    if kind == "competitor_organic" and "." not in ref:
        raise KeywordSourceError(
            f"{label}.source_ref must name the competitor domain for a competitor_organic source"
        )

    words = entry["keywords"]
    if not isinstance(words, Sequence) or isinstance(words, str) or not words:
        raise KeywordSourceError(f"{label}.keywords must be a non-empty array")
    cleaned = [_text(word, f"{label}.keywords[]", limit=120) for word in words]
    return {
        "source_kind": kind,
        "source_ref": ref,
        "provider": _text(entry["provider"], f"{label}.provider", limit=60),
        "collected_at": _text(entry["collected_at"], f"{label}.collected_at", limit=40),
        "keywords": cleaned,
    }


def collect_candidates(
    receipt_path: Path,
    *,
    collected_at: str | None = None,
) -> dict[str, Any]:
    """Merge source receipts into one deduped, fully attributed candidate list."""
    receipt_bytes = Path(receipt_path).read_bytes()
    receipt = json.loads(receipt_bytes.decode("utf-8"))
    if not isinstance(receipt, Mapping):
        raise KeywordSourceError("receipt must be an object")
    expected = {"schema_version", "batch_id", "author", "sources"}
    if set(receipt) != expected:
        raise KeywordSourceError(f"receipt keys must be exactly {sorted(expected)}")
    if receipt["schema_version"] != RECEIPT_SCHEMA_VERSION:
        raise KeywordSourceError("receipt schema_version is not supported")
    batch_id = _text(receipt["batch_id"], "receipt.batch_id", limit=64)
    if not _BATCH_ID.match(batch_id):
        raise KeywordSourceError("receipt.batch_id is invalid")
    author = _actor(receipt["author"], "receipt.author")

    raw_sources = receipt["sources"]
    if not isinstance(raw_sources, Sequence) or isinstance(raw_sources, str) or not raw_sources:
        raise KeywordSourceError("receipt.sources must be a non-empty array")
    sources = [_validate_source(entry, index) for index, entry in enumerate(raw_sources, start=1)]

    seen_refs: set[tuple[str, str]] = set()
    for source in sources:
        key = (source["source_kind"], source["source_ref"].casefold())
        if key in seen_refs:
            raise KeywordSourceError(
                f"source {source['source_ref']!r} appears twice for kind {source['source_kind']!r}"
            )
        seen_refs.add(key)

    merged: dict[str, dict[str, Any]] = {}
    per_source: list[dict[str, Any]] = []
    total_raw = 0

    for source in sources:
        within: set[str] = set()
        contributed = 0
        for word in source["keywords"]:
            total_raw += 1
            key = normalize(word)
            if key in within:
                continue          # the same source repeating itself is not corroboration
            within.add(key)
            entry = merged.get(key)
            if entry is None:
                merged[key] = {
                    "keyword": word,
                    "normalized": key,
                    "sources": [{"source_kind": source["source_kind"],
                                 "source_ref": source["source_ref"]}],
                }
                contributed += 1
            else:
                entry["sources"].append({"source_kind": source["source_kind"],
                                         "source_ref": source["source_ref"]})
        per_source.append({
            "source_kind": source["source_kind"],
            "source_ref": source["source_ref"],
            "provider": source["provider"],
            "collected_at": source["collected_at"],
            "keywords_supplied": len(source["keywords"]),
            "keywords_new": contributed,
        })

    candidates = []
    for entry in merged.values():
        entry["source_count"] = len(entry["sources"])
        entry["distinct_source_kinds"] = sorted({s["source_kind"] for s in entry["sources"]})
        candidates.append(entry)
    # Corroboration first: a word several independent sources rank for is a
    # stronger candidate than one seen once. This orders the lookup queue; it
    # is not a threshold and decides nothing on its own.
    candidates.sort(key=lambda row: (-row["source_count"], row["normalized"]))
    for position, row in enumerate(candidates, start=1):
        row["lookup_order"] = position

    timestamp = collected_at or _dt.datetime.now(_dt.timezone.utc).astimezone().replace(
        microsecond=0
    ).isoformat()
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": "keyword_source",
        "batch_id": batch_id,
        "author": author,
        "receipt_digest": _bytes_digest(receipt_bytes),
        "collected_at": timestamp,
        "sources": per_source,
        "counts": {
            "sources": len(sources),
            "keywords_supplied": total_raw,
            "unique_candidates": len(candidates),
            "corroborated": sum(1 for row in candidates if row["source_count"] > 1),
        },
        "candidates": candidates,
    }
    result["candidates_digest"] = _digest(
        {k: v for k, v in result.items() if k != "candidates_digest"}
    )
    return result


def build_lookup_worklist(candidates: Mapping[str, Any]) -> dict[str, Any]:
    """The per-keyword lookup queue: what to check, in what order, and why."""
    return {
        "schema_version": "reddit-opportunity-radar.keyword-lookup-worklist/v1",
        "batch_id": candidates["batch_id"],
        "candidates_digest": candidates["candidates_digest"],
        "instructions": [
            "逐词查 Volume / Keyword Difficulty / CPC，按 lookup_order 从上往下。",
            "Semrush 免费档的 Keyword Overview 可逐词查询，不需要导出权限。",
            "查不到的指标留空或填 n/a，导入时会记为 unavailable 并判不通过，不要填 0。",
            "把结果整理成 CSV（Keyword / Intent / Volume / Keyword Difficulty / CPC）后交给 keyword import。",
            "source_count > 1 表示多个独立来源都排这个词，优先查；这只是排队顺序，不是判据。",
        ],
        "required_columns": ["Keyword", "Intent", "Volume", "Keyword Difficulty", "CPC"],
        "lookups": [
            {
                "lookup_order": row["lookup_order"],
                "keyword": row["keyword"],
                "source_count": row["source_count"],
                "source_kinds": row["distinct_source_kinds"],
            }
            for row in candidates["candidates"]
        ],
    }


def write_keyword_candidates(candidates: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    """Atomically publish the candidate list, the lookup worklist and a manifest."""
    if candidates.get("schema_version") != SCHEMA_VERSION:
        raise KeywordSourceError("invalid candidate set")
    expected = _digest({k: v for k, v in candidates.items() if k != "candidates_digest"})
    if candidates.get("candidates_digest") != expected:
        raise KeywordSourceError("candidates digest does not match its content")

    target = Path(output_dir)
    if target.exists():
        raise KeywordSourceError(f"output directory already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(target.parent)))
    try:
        artifacts: dict[str, Any] = {}
        for name, payload in (
            ("keyword-candidates.json", dict(candidates)),
            ("lookup-worklist.json", build_lookup_worklist(candidates)),
        ):
            data = _pretty_json(payload)
            (staging / name).write_bytes(data)
            artifacts[name] = {
                "path": name, "mime": "application/json",
                "size": len(data), "sha256": _bytes_digest(data),
            }
        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "batch_id": candidates["batch_id"],
            "stage": "keyword_source",
            "state": "waiting_for_metric_lookup",
            "waiting_for": "metric_lookup",
            "generated_at": candidates["collected_at"],
            "started_at": candidates["collected_at"],
            "finished_at": candidates["collected_at"],
            "candidates_digest": candidates["candidates_digest"],
            "receipt_digest": candidates["receipt_digest"],
            "counts": dict(candidates["counts"]),
            "adapter_versions": {"keyword_source": SCHEMA_VERSION},
            "output_artifacts": artifacts,
            "artifacts": artifacts,
            "files": sorted([*artifacts, "manifest.json"]),
            "limitations": [
                "offline merge only; no keyword was fetched or invented here",
                "every candidate carries the sources it came from",
                "corroboration orders the lookup queue and decides nothing",
            ],
        }
        manifest["manifest_digest"] = _digest(manifest)
        (staging / "manifest.json").write_bytes(_pretty_json(manifest))
        _publish_staging_directory(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest
