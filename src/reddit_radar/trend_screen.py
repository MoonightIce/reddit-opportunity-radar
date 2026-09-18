"""S0b: drop dead keywords before paying for a metric lookup.

`estimate template` cost a Semrush lookup, cleared every threshold, reached the
shortlist — and was then vetoed on a Google Trends curve that had collapsed 77%
ten weeks earlier. Trends is free and unmetered; the metric lookup is the
bottleneck. Checking the free thing first would have saved that entirely.

This screen is economic, not authoritative. S3 still renders the binding
seasonality verdict later, with whatever context it has by then.

**A screen without a control cannot be trusted.** On 2026-09-17 five unrelated
template keywords all fell 44-56% starting the same week, 2026-07-12. Read one
curve at a time each looked like a demand collapse; read together, the
simultaneity could equally mean the data source moved rather than the demand.
A control settled it — `coffee maker` rose 16% over the same window, so the
fall was real. The suspicion was wrong; the mechanism it produced is kept,
because nothing in the curves themselves could have told the two apart. So
every screen must observe control keywords whose interest is expected to hold,
and if a control falls too, the screen drops nothing and says why.

Scope of a control: it licenses reading *these* curves, not the direction they
belong to. On 2026-09-18 a direction-level screen found the whole online-tool
category down 27% year over year while seven non-tool controls all rose. A
keyword-level control cannot surface that; see `trend_api` and
`data/raw/direction-screen-2026-09-18/`.

**The caution runs the opposite way from S3.** There, a check that cannot be
established withholds clearance — the final gate defaults to deny. Here, a
curve that cannot be read *keeps* the keyword, because dropping on absent
evidence would discard real candidates to save a lookup. A screen must never
be the reason a good keyword disappears.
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
from .keyword_source import SCHEMA_VERSION as CANDIDATES_SCHEMA_VERSION

SCHEMA_VERSION = "reddit-opportunity-radar.trend-screen/v1"
MANIFEST_SCHEMA_VERSION = "reddit-opportunity-radar.trend-screen-manifest/v1"
RECEIPT_SCHEMA_VERSION = "reddit-opportunity-radar.trend-observation-receipt/v1"

# verdict -> (keeps the keyword?, why)
VERDICTS: dict[str, tuple[bool, str]] = {
    "stable": (True, "全年热度平稳，值得花一次指标查询"),
    "declining": (False, "热度持续下滑且未回升；指标是滞后均值，会高估当前需求"),
    "seasonal": (False, "只在一年中某时段有量，不值得为此做站"),
    "insufficient_data": (True, "曲线读不出来；证据不足不构成丢弃理由，保留待查"),
}
DROPPING_VERDICTS = tuple(v for v, (keep, _) in VERDICTS.items() if not keep)


#: A control that does not hold invalidates the batch's trend reading.
CONTROL_HOLDS = ("stable",)


class TrendScreenError(ValueError):
    """Raised when a trend observation cannot justify what it decides."""


def _text(value: Any, label: str, *, limit: int = 600) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TrendScreenError(f"{label} must be a non-empty string")
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise TrendScreenError(f"{label} exceeds {limit} characters")
    return cleaned


def _actor(value: Any, label: str) -> dict[str, str]:
    if not isinstance(value, Mapping) or set(value) != {"actor_type", "actor_id"}:
        raise TrendScreenError(f"{label} must be {{actor_type, actor_id}}")
    return {
        "actor_type": _text(value["actor_type"], f"{label}.actor_type", limit=40),
        "actor_id": _text(value["actor_id"], f"{label}.actor_id", limit=80),
    }


def screen_candidates(
    candidates: Mapping[str, Any],
    receipt_path: Path,
    *,
    screened_at: str | None = None,
) -> dict[str, Any]:
    """Keep or drop each observed keyword; anything unobserved is kept untouched."""
    if candidates.get("schema_version") != CANDIDATES_SCHEMA_VERSION:
        raise TrendScreenError("input is not a supported keyword candidate set")
    pool = {row["keyword"] for row in candidates.get("candidates") or []}
    if not pool:
        raise TrendScreenError("candidate set is empty")

    receipt_bytes = Path(receipt_path).read_bytes()
    receipt = json.loads(receipt_bytes.decode("utf-8"))
    expected = {"schema_version", "batch_id", "provider", "geo", "window", "author",
                "controls", "items"}
    if not isinstance(receipt, Mapping) or set(receipt) != expected:
        raise TrendScreenError(f"receipt keys must be exactly {sorted(expected)}")
    if receipt["schema_version"] != RECEIPT_SCHEMA_VERSION:
        raise TrendScreenError("receipt schema_version is not supported")
    if receipt["batch_id"] != candidates["batch_id"]:
        raise TrendScreenError("receipt batch_id does not match the candidate set")
    author = _actor(receipt["author"], "receipt.author")

    raw_controls = receipt["controls"]
    if not isinstance(raw_controls, Sequence) or isinstance(raw_controls, str) or not raw_controls:
        raise TrendScreenError(
            "receipt.controls must name at least one control keyword; a screen without "
            "a control cannot tell a real decline from a moved data source"
        )
    controls: list[dict[str, Any]] = []
    for index, entry in enumerate(raw_controls, start=1):
        label = f"receipt.controls[{index}]"
        if not isinstance(entry, Mapping) or set(entry) != {"keyword", "verdict", "evidence"}:
            raise TrendScreenError(f"{label} must be {{keyword, verdict, evidence}}")
        keyword = _text(entry["keyword"], f"{label}.keyword", limit=120)
        if keyword in pool:
            raise TrendScreenError(
                f"{label}.keyword {keyword!r} is in the candidate set; a control must be external"
            )
        verdict = _text(entry["verdict"], f"{label}.verdict", limit=40)
        if verdict not in VERDICTS:
            raise TrendScreenError(f"{label}.verdict must be one of {sorted(VERDICTS)}")
        controls.append({"keyword": keyword, "verdict": verdict,
                         "evidence": _text(entry["evidence"], f"{label}.evidence"),
                         "held": verdict in CONTROL_HOLDS})
    controls_held = all(c["held"] for c in controls)

    items = receipt["items"]
    if not isinstance(items, Sequence) or isinstance(items, str) or not items:
        raise TrendScreenError("receipt.items must be a non-empty array")

    observations: dict[str, dict[str, Any]] = {}
    for index, entry in enumerate(items, start=1):
        label = f"receipt.items[{index}]"
        if not isinstance(entry, Mapping) or set(entry) != {"keyword", "verdict", "evidence"}:
            raise TrendScreenError(f"{label} must be {{keyword, verdict, evidence}}")
        keyword = _text(entry["keyword"], f"{label}.keyword", limit=120)
        if keyword not in pool:
            raise TrendScreenError(f"{label}.keyword {keyword!r} is not in the candidate set")
        if keyword in observations:
            raise TrendScreenError(f"receipt observes {keyword!r} more than once")
        verdict = _text(entry["verdict"], f"{label}.verdict", limit=40)
        if verdict not in VERDICTS:
            raise TrendScreenError(
                f"{label}.verdict must be one of {sorted(VERDICTS)}, got {verdict!r}"
            )
        # Dropping a candidate is a decision; it has to show the curve it read.
        observations[keyword] = {
            "keyword": keyword,
            "verdict": verdict,
            "evidence": _text(entry["evidence"], f"{label}.evidence"),
            "kept": VERDICTS[verdict][0],
            "reason": VERDICTS[verdict][1],
        }

    kept, dropped, unobserved, withheld = [], [], [], []
    for row in candidates["candidates"]:
        keyword = row["keyword"]
        seen = observations.get(keyword)
        if seen is None:
            unobserved.append(keyword)     # never screened, never dropped
            kept.append(keyword)
        elif seen["kept"]:
            kept.append(keyword)
        elif not controls_held:
            # The control moved too, so this "decline" may be the data source.
            # Record the reading, keep the keyword.
            withheld.append(seen)
            kept.append(keyword)
        else:
            dropped.append(seen)

    drop_counts: dict[str, int] = {}
    for row in dropped:
        drop_counts[row["verdict"]] = drop_counts.get(row["verdict"], 0) + 1

    timestamp = screened_at or _dt.datetime.now(_dt.timezone.utc).astimezone().replace(
        microsecond=0
    ).isoformat()
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": "trend_screen",
        "batch_id": candidates["batch_id"],
        "candidates_digest": candidates["candidates_digest"],
        "receipt_digest": _bytes_digest(receipt_bytes),
        "provider": _text(receipt["provider"], "receipt.provider", limit=60),
        "geo": _text(receipt["geo"], "receipt.geo", limit=8),
        "window": _text(receipt["window"], "receipt.window", limit=40),
        "author": author,
        "screened_at": timestamp,
        "controls": controls,
        "controls_held": controls_held,
        "counts": {
            "candidates": len(pool),
            "observed": len(observations),
            "kept": len(kept),
            "dropped": len(dropped),
            "withheld_by_control": len(withheld),
            "unobserved_kept": len(unobserved),
        },
        "dropped_by_verdict": dict(sorted(drop_counts.items())),
        "kept_keywords": kept,
        "dropped_keywords": dropped,
        "withheld_drops": withheld,
        "observations": [observations[k] for k in sorted(observations)],
        "notes": [
            "本阶段是省查询的预筛，不是判定；最终季节性判定仍由 S3 作出。",
            "读不出曲线一律保留——证据不足不构成丢弃理由，方向与 S3 的 unverified 相反。",
            "未观测的候选原样保留，不因未被筛到而消失。",
            "每个被丢弃的词都附实际读到的曲线证据。",
            "对照词未保持稳定时，整批趋势读数不可信，本阶段不丢弃任何词。",
        ],
    }
    result["screen_digest"] = _digest({k: v for k, v in result.items() if k != "screen_digest"})
    return result


def write_screen(screen: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    """Atomically publish the screened pool and a manifest."""
    if screen.get("schema_version") != SCHEMA_VERSION:
        raise TrendScreenError("invalid trend screen")
    expected = _digest({k: v for k, v in screen.items() if k != "screen_digest"})
    if screen.get("screen_digest") != expected:
        raise TrendScreenError("screen digest does not match its content")

    target = Path(output_dir)
    if target.exists():
        raise TrendScreenError(f"output directory already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(target.parent)))
    try:
        artifacts: dict[str, Any] = {}
        for name, payload in (
            ("trend-screen.json", dict(screen)),
            ("screened-candidates.json", {
                "schema_version": SCHEMA_VERSION,
                "batch_id": screen["batch_id"],
                "candidates_digest": screen["candidates_digest"],
                "screen_digest": screen["screen_digest"],
                "keywords": list(screen["kept_keywords"]),
            }),
        ):
            data = _pretty_json(payload)
            (staging / name).write_bytes(data)
            artifacts[name] = {
                "path": name, "mime": "application/json",
                "size": len(data), "sha256": _bytes_digest(data),
            }
        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "batch_id": screen["batch_id"],
            "stage": "trend_screen",
            "state": "screened",
            "waiting_for": "metric_lookup",
            "generated_at": screen["screened_at"],
            "started_at": screen["screened_at"],
            "finished_at": screen["screened_at"],
            "candidates_digest": screen["candidates_digest"],
            "screen_digest": screen["screen_digest"],
            "provider": screen["provider"],
            "geo": screen["geo"],
            "window": screen["window"],
            "counts": dict(screen["counts"]),
            "controls_held": screen["controls_held"],
            "dropped_by_verdict": dict(screen["dropped_by_verdict"]),
            "adapter_versions": {"trend_screen": SCHEMA_VERSION},
            "output_artifacts": artifacts,
            "artifacts": artifacts,
            "files": sorted([*artifacts, "manifest.json"]),
            "limitations": [
                "offline screening only; the reviewer reads the curve",
                "an unreadable curve keeps the keyword; only observed decline drops it",
                "screening saves lookups and does not replace S3's seasonality verdict",
                "a control that does not hold suspends all dropping for the batch",
            ],
        }
        manifest["manifest_digest"] = _digest(manifest)
        (staging / "manifest.json").write_bytes(_pretty_json(manifest))
        _publish_staging_directory(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest
