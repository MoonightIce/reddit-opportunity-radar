"""S2c: the two levers that move a rejected keyword, from the source material.

Two findings in the recovered articles say a rejection is not always final.

**换国家.** The same `timestamp` scores 98 in the US, 86 in India, 47 in France
and 12 in Japan. Difficulty is a property of a keyword *in a market*, and the
chain freezes one market per batch, so a keyword refused on KD may be workable
somewhere else — 《关键字优化难度分析工具》 ends by suggesting a French version.

**加限定词.** `mothers day` needs 123 referring domains; `mothers day 2023`
needs 24 and still carries 2.3M searches. A qualifier can collapse difficulty
while barely touching volume, and the family tree already knows which
qualified forms exist.

This proposes lookups, never outcomes. No metric is estimated, extrapolated or
invented: a lever says "this is worth re-checking, here, for this reason", and
the numbers still have to be observed.
"""

from __future__ import annotations

import datetime as _dt
import json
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
from .keyword_import import SCHEMA_VERSION as RANKING_SCHEMA_VERSION

SCHEMA_VERSION = "reddit-opportunity-radar.keyword-levers/v1"
MANIFEST_SCHEMA_VERSION = "reddit-opportunity-radar.keyword-levers-manifest/v1"

# Which rejection reasons each lever can plausibly address, and why.
LEVERS: dict[str, dict[str, Any]] = {
    "alternate_market": {
        "addresses": ("above_max_kd", "below_min_search_volume"),
        "rationale": "难度与搜索量都是「关键词 × 市场」的属性；同一 timestamp 在美国 98、印度 86、法国 47、日本 12。",
        "source": "docs/keyword-selection-standard.md J 节《关键字优化难度分析工具》",
        "check": "在其它市场重查 Volume / KD / CPC，逐个市场单独判定。",
    },
    "add_qualifier": {
        "addresses": ("above_max_kd",),
        "rationale": "加限定词可大幅降难度而几乎不掉量：mothers day 需 123 个外链，mothers day 2023 只需 24，量仍 230 万。",
        "source": "docs/keyword-selection-standard.md K 节《优化难度不高但搜索量不小的关键词》",
        "check": "对候选限定形式逐个查 Volume / KD / CPC；限定后量可能掉，必须实测。",
    },
}
# Not a recommendation of where to build — only markets the source itself names.
DOCUMENTED_MARKETS = ("US", "IN", "FR", "JP", "DE", "GB")


class KeywordLeverError(ValueError):
    """Raised when lever proposals cannot be grounded in a real rejection."""


def _read_rejected(ranking_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    path = Path(ranking_dir) / "rejected-keywords.json"
    if not path.is_file():
        raise KeywordLeverError(
            f"ranking dir has no rejected-keywords.json: {ranking_dir}"
        )
    payload = json.loads(path.read_text("utf-8"))
    if payload.get("schema_version") != RANKING_SCHEMA_VERSION:
        raise KeywordLeverError("rejected-keywords.json is not a supported ranking artifact")
    rows = payload.get("keywords")
    if not isinstance(rows, Sequence):
        raise KeywordLeverError("rejected-keywords.json has no keyword list")
    return payload, list(rows)


def _qualified_forms(keyword: str, family: Mapping[str, Any] | None) -> list[str]:
    """Qualified variants already observed in the pool — never invented ones."""
    if not family:
        return []
    for row in family.get("keywords", []):
        if row["keyword"] == keyword:
            return list(row.get("children") or [])
    return []


def propose_levers(
    ranking_dir: Path,
    *,
    family_dir: Path | None = None,
    current_market: str = "US",
    proposed_at: str | None = None,
) -> dict[str, Any]:
    """For every rejected keyword, name the levers its rejection reasons allow."""
    payload, rejected = _read_rejected(Path(ranking_dir))
    family: Mapping[str, Any] | None = None
    if family_dir is not None:
        path = Path(family_dir) / "keyword-families.json"
        if not path.is_file():
            raise KeywordLeverError(f"family dir has no keyword-families.json: {family_dir}")
        family = json.loads(path.read_text("utf-8"))

    proposals: list[dict[str, Any]] = []
    lever_counts: dict[str, int] = {}
    no_lever = 0

    for row in rejected:
        keyword = row["keyword"]
        reasons = set(row.get("reasons") or [])
        applicable: list[dict[str, Any]] = []

        for name, lever in LEVERS.items():
            hit = sorted(reasons & set(lever["addresses"]))
            if not hit:
                continue
            proposal: dict[str, Any] = {
                "lever": name,
                "because": hit,
                "rationale": lever["rationale"],
                "source": lever["source"],
                "check": lever["check"],
            }
            if name == "alternate_market":
                proposal["markets_to_check"] = [
                    m for m in DOCUMENTED_MARKETS if m != current_market
                ]
                proposal["caveat"] = (
                    "换市场同时改变量与难度，两者都要重测；本清单只是文档点名过的市场，不是选址建议。"
                )
            else:
                forms = _qualified_forms(keyword, family)
                if not forms:
                    # No observed qualified form means nothing concrete to check.
                    continue
                proposal["qualified_forms_to_check"] = forms
                proposal["caveat"] = "限定形式取自已观测的词族子节点，未凭空生成。"
            applicable.append(proposal)
            lever_counts[name] = lever_counts.get(name, 0) + 1

        if not applicable:
            no_lever += 1
        proposals.append({
            "keyword": keyword,
            "rejected_for": sorted(reasons),
            "observed": {
                "volume": row.get("volume"),
                "keyword_difficulty": row.get("keyword_difficulty"),
                "cpc": row.get("cpc"),
            },
            "levers": applicable,
        })

    proposals.sort(key=lambda p: (-len(p["levers"]), p["keyword"]))
    timestamp = proposed_at or _dt.datetime.now(_dt.timezone.utc).astimezone().replace(
        microsecond=0
    ).isoformat()

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": "keyword_levers",
        "batch_id": payload["batch_id"],
        "ranking_digest": payload["ranking_digest"],
        "rules_digest": payload["rules_digest"],
        "current_market": current_market,
        "family_digest": family.get("family_digest") if family else None,
        "proposed_at": timestamp,
        "counts": {
            "rejected": len(rejected),
            "with_lever": len(rejected) - no_lever,
            "without_lever": no_lever,
            "by_lever": dict(sorted(lever_counts.items())),
        },
        "proposals": proposals,
        "notes": [
            "本阶段只提出「该重查什么」，不估算、不外推、不生成任何指标。",
            "换市场会同时改变量与难度，两者都必须在目标市场重新观测。",
            "限定形式只取自已观测的词族子节点；没有子节点就不提这条杠杆。",
            "重查结果应作为新批次，不得回填进已冻结的本批。",
        ],
    }
    result["levers_digest"] = _digest({k: v for k, v in result.items() if k != "levers_digest"})
    return result


def write_levers(levers: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    """Atomically publish the lever proposals and a manifest."""
    if levers.get("schema_version") != SCHEMA_VERSION:
        raise KeywordLeverError("invalid lever proposal set")
    expected = _digest({k: v for k, v in levers.items() if k != "levers_digest"})
    if levers.get("levers_digest") != expected:
        raise KeywordLeverError("levers digest does not match its content")

    target = Path(output_dir)
    if target.exists():
        raise KeywordLeverError(f"output directory already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(target.parent)))
    try:
        data = _pretty_json(dict(levers))
        (staging / "keyword-levers.json").write_bytes(data)
        artifact = {
            "path": "keyword-levers.json", "mime": "application/json",
            "size": len(data), "sha256": _bytes_digest(data),
        }
        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "batch_id": levers["batch_id"],
            "stage": "keyword_levers",
            "state": "proposed",
            "waiting_for": "lever_retry_batch",
            "generated_at": levers["proposed_at"],
            "started_at": levers["proposed_at"],
            "finished_at": levers["proposed_at"],
            "ranking_digest": levers["ranking_digest"],
            "rules_digest": levers["rules_digest"],
            "family_digest": levers["family_digest"],
            "levers_digest": levers["levers_digest"],
            "current_market": levers["current_market"],
            "counts": dict(levers["counts"]),
            "adapter_versions": {"keyword_levers": SCHEMA_VERSION},
            "output_artifacts": {"keyword-levers.json": artifact},
            "artifacts": {"keyword-levers.json": artifact},
            "files": ["keyword-levers.json", "manifest.json"],
            "limitations": [
                "offline proposal only; no metric was fetched, estimated or extrapolated",
                "a lever names what to re-check, never what the result will be",
                "retries belong in a new batch; this batch's rules stay frozen",
            ],
        }
        manifest["manifest_digest"] = _digest(manifest)
        (staging / "manifest.json").write_bytes(_pretty_json(manifest))
        _publish_staging_directory(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest
