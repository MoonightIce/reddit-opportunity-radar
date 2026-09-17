"""S3: the vetoes that numbers cannot see.

A keyword can clear every threshold in S2 and still be unbuildable. The
source material names five ways that happens, and each one is settled by
looking at a real SERP or Trends curve rather than by arithmetic:

* seasonal volume that is not there most of the year;
* Google answering the query itself, so ranking earns no click;
* strong domains packed into the top results;
* the phrasing people actually use carrying a far higher difficulty;
* traffic that cannot be monetised at all.

A check can also fail to happen. "We looked and it disqualifies" and "we never
established it" lead to the same outcome for the keyword — it is not cleared —
but they are different facts with different remedies, so `unverified` is its
own verdict and never reads as a pass.

The CLI never decides any of these. It publishes a template, validates that
a reviewer covered every shortlisted keyword with stated evidence, and then
computes the verdict mechanically. Any veto vetoes the keyword.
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
from .metric_value import MetricValueError, parse_metric_value

SCHEMA_VERSION = "reddit-opportunity-radar.serp-verification/v1"
MANIFEST_SCHEMA_VERSION = "reddit-opportunity-radar.serp-verification-manifest/v1"
TEMPLATE_SCHEMA_VERSION = "reddit-opportunity-radar.serp-verification-template/v1"

# Each check: (field, passing verdict, vetoing verdict, why it vetoes)
UNVERIFIED = "unverified"

VETOES: tuple[tuple[str, str, str, str], ...] = (
    ("seasonality", "stable", "seasonal",
     "搜索量只在一年中某个时段出现，不值得为此做站"),
    ("google_answers_directly", "no", "yes",
     "谷歌在结果页直接给出答案或结果由视频占据，排上去也拿不到点击"),
    ("authority_pressure", "clear", "blocked",
     "前 N 名高权重域名密度过高，纯 SEO 打不过"),
    ("common_phrasing", "no_escalation", "escalates",
     "用户真正常用的说法难度暴涨，实际要做的是那个更难的词"),
    ("monetizable", "yes", "no",
     "流量无法承接：既放不了广告也接不了支付"),
)
_FIELDS = {name for name, *_ in VETOES}
_MAX_EVIDENCE = 800


class SerpVerificationError(ValueError):
    """Raised when a verification receipt does not cover the shortlist honestly."""


def _text(value: Any, label: str, *, limit: int = _MAX_EVIDENCE, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise SerpVerificationError(f"{label} must be a non-empty string")
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise SerpVerificationError(f"{label} exceeds {limit} characters")
    return cleaned


def _actor(value: Any, label: str) -> dict[str, str]:
    if not isinstance(value, Mapping) or set(value) != {"actor_type", "actor_id"}:
        raise SerpVerificationError(f"{label} must be {{actor_type, actor_id}}")
    return {
        "actor_type": _text(value["actor_type"], f"{label}.actor_type", limit=40),
        "actor_id": _text(value["actor_id"], f"{label}.actor_id", limit=80),
    }


def _read_ranking(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    ranked_path = run_dir / "ranked-keywords.json"
    short_path = run_dir / "shortlist.json"
    manifest_path = run_dir / "manifest.json"
    for path in (ranked_path, short_path, manifest_path):
        if not path.is_file():
            raise SerpVerificationError(
                f"run-dir is not a keyword ranking stage: missing {path.name}"
            )
    ranking = json.loads(ranked_path.read_text("utf-8"))
    shortlist = json.loads(short_path.read_text("utf-8"))
    manifest = json.loads(manifest_path.read_text("utf-8"))
    if ranking.get("schema_version") != RANKING_SCHEMA_VERSION:
        raise SerpVerificationError("run-dir does not hold a supported keyword ranking")
    if manifest.get("waiting_for") != "serp_verification":
        raise SerpVerificationError(
            f"run-dir is not waiting for SERP verification "
            f"(waiting_for={manifest.get('waiting_for')!r})"
        )
    expected = _digest({k: v for k, v in ranking.items() if k != "ranking_digest"})
    if ranking.get("ranking_digest") != expected:
        raise SerpVerificationError("ranking digest does not match its content")
    if shortlist.get("ranking_digest") != ranking.get("ranking_digest"):
        raise SerpVerificationError("shortlist is not bound to this ranking")
    return ranking, manifest, list(shortlist.get("keywords") or [])


def build_verification_template(run_dir: Path) -> dict[str, Any]:
    """Publish the reviewer's worklist: every shortlisted keyword, every check."""
    ranking, manifest, shortlist = _read_ranking(Path(run_dir))
    return {
        "schema_version": TEMPLATE_SCHEMA_VERSION,
        "batch_id": ranking["batch_id"],
        "plan_digest": ranking["plan_digest"],
        "rules_digest": ranking["rules_digest"],
        "ranking_digest": ranking["ranking_digest"],
        "prior_stage_manifest_digest": manifest["manifest_digest"],
        "checks": [
            {"field": field, "pass": ok, "veto": bad, "vetoes_when": why}
            for field, ok, bad, why in VETOES
        ],
        "instructions": [
            "逐词实际打开谷歌搜索结果页与 Google Trends，不要凭印象判断。",
            "authority_pressure：看前 N 名里高权重域名的密度，不是只看第一名是谁。",
            "common_phrasing：查用户真正常用的说法，其 KD 可能远高于本词；"
            "拿不到 KD 时填 null 并给出 unavailable_reason。",
            "每一项都必须给出 evidence，写下实际看到的东西。",
            "任一项判为 veto，该关键词即被否决。",
            "reviewer 如实署名；agent 观测就写 actor_type=agent，不要冒充人工。",
        ],
        "keywords": [
            {"keyword": row["keyword"], "rank": row["rank"], "kdroi": row["kdroi"]}
            for row in shortlist
        ],
    }


def _verdict(entry: Mapping[str, Any], field: str, ok: str, bad: str, keyword: str) -> tuple[str, str]:
    block = entry.get(field)
    label = f"keyword {keyword!r}.{field}"
    if not isinstance(block, Mapping) or set(block) - {"verdict", "evidence", "detail"} or "verdict" not in block:
        raise SerpVerificationError(f"{label} must be {{verdict, evidence[, detail]}}")
    verdict = _text(block.get("verdict"), f"{label}.verdict", limit=40)
    if verdict not in (ok, bad, UNVERIFIED):
        raise SerpVerificationError(
            f"{label}.verdict must be {ok!r}, {bad!r} or {UNVERIFIED!r}, got {verdict!r}"
        )
    # An unverified check must say why it could not be established; without that
    # it is indistinguishable from nobody bothering.
    evidence = _text(block.get("evidence"), f"{label}.evidence")
    if field == "common_phrasing" and "detail" in block:
        detail = block["detail"]
        if not isinstance(detail, Mapping) or "kd" not in detail:
            raise SerpVerificationError(f"{label}.detail must carry the common phrasing's kd")
        try:
            parse_metric_value(detail["kd"], f"{label}.detail.kd", kind="kd")
        except MetricValueError as exc:
            raise SerpVerificationError(str(exc)) from exc
    return verdict, evidence


def import_serp_verification(
    run_dir: Path,
    receipt_path: Path,
    output_dir: Path,
    *,
    verified_at: str | None = None,
) -> dict[str, Any]:
    """Validate a reviewer's receipt against the shortlist and compute verdicts."""
    run_dir = Path(run_dir)
    ranking, prior_manifest, shortlist = _read_ranking(run_dir)
    receipt_bytes = Path(receipt_path).read_bytes()
    receipt = json.loads(receipt_bytes.decode("utf-8"))

    if not isinstance(receipt, Mapping):
        raise SerpVerificationError("receipt must be an object")
    expected_keys = {"schema_version", "batch_id", "ranking_digest", "author", "items"}
    if set(receipt) != expected_keys:
        raise SerpVerificationError(f"receipt keys must be exactly {sorted(expected_keys)}")
    if receipt["schema_version"] != SCHEMA_VERSION:
        raise SerpVerificationError("receipt schema_version is not supported")
    if receipt["batch_id"] != ranking["batch_id"]:
        raise SerpVerificationError("receipt batch_id does not match the ranking")
    if receipt["ranking_digest"] != ranking["ranking_digest"]:
        raise SerpVerificationError("receipt is not bound to this ranking")
    author = _actor(receipt["author"], "receipt.author")

    items = receipt["items"]
    if not isinstance(items, Sequence) or isinstance(items, str) or not items:
        raise SerpVerificationError("receipt.items must be a non-empty array")

    expected_words = [row["keyword"] for row in shortlist]
    seen: list[str] = []
    results: list[dict[str, Any]] = []
    veto_counts: dict[str, int] = {}
    unverified_counts: dict[str, int] = {}

    for index, entry in enumerate(items, start=1):
        if not isinstance(entry, Mapping):
            raise SerpVerificationError(f"receipt.items[{index}] must be an object")
        allowed = {"keyword", "observed_at", "provider", "country", "device", "reviewer", *_FIELDS}
        if set(entry) != allowed:
            missing = sorted(allowed - set(entry))
            extra = sorted(set(entry) - allowed)
            raise SerpVerificationError(
                f"receipt.items[{index}] keys are invalid (missing={missing} unexpected={extra})"
            )
        keyword = _text(entry["keyword"], f"receipt.items[{index}].keyword", limit=120)
        if keyword in seen:
            raise SerpVerificationError(f"receipt covers {keyword!r} more than once")
        seen.append(keyword)

        vetoes: list[dict[str, str]] = []
        unverified: list[dict[str, str]] = []
        checks: dict[str, Any] = {}
        for field, ok, bad, why in VETOES:
            verdict, evidence = _verdict(entry, field, ok, bad, keyword)
            checks[field] = {"verdict": verdict, "evidence": evidence, "passed": verdict == ok}
            if verdict == bad:
                vetoes.append({"check": field, "reason": why})
                veto_counts[field] = veto_counts.get(field, 0) + 1
            elif verdict == UNVERIFIED:
                unverified.append({"check": field, "reason": "未能核验，不得计为通过"})
                unverified_counts[field] = unverified_counts.get(field, 0) + 1

        # A veto is decisive; an unverified check only withholds clearance.
        if vetoes:
            verdict_label = "vetoed"
        elif unverified:
            verdict_label = "incomplete"
        else:
            verdict_label = "cleared"
        results.append({
            "keyword": keyword,
            "reviewer": _actor(entry["reviewer"], f"receipt.items[{index}].reviewer"),
            "observed_at": _text(entry["observed_at"], f"receipt.items[{index}].observed_at", limit=40),
            "provider": _text(entry["provider"], f"receipt.items[{index}].provider", limit=40),
            "country": _text(entry["country"], f"receipt.items[{index}].country", limit=8),
            "device": _text(entry["device"], f"receipt.items[{index}].device", limit=16),
            "checks": checks,
            "vetoes": vetoes,
            "unverified": unverified,
            "verdict": verdict_label,
        })

    if sorted(seen) != sorted(expected_words):
        missing = sorted(set(expected_words) - set(seen))
        extra = sorted(set(seen) - set(expected_words))
        raise SerpVerificationError(
            f"receipt must cover the shortlist exactly (missing={missing} unexpected={extra})"
        )

    cleared = [row for row in results if row["verdict"] == "cleared"]
    incomplete = [row for row in results if row["verdict"] == "incomplete"]
    timestamp = verified_at or _dt.datetime.now(_dt.timezone.utc).astimezone().replace(
        microsecond=0
    ).isoformat()

    verification: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": "serp_verification",
        "batch_id": ranking["batch_id"],
        "plan_digest": ranking["plan_digest"],
        "rules_digest": ranking["rules_digest"],
        "ranking_digest": ranking["ranking_digest"],
        "prior_stage_manifest_digest": prior_manifest["manifest_digest"],
        "receipt_digest": _bytes_digest(receipt_bytes),
        "author": author,
        "verified_at": timestamp,
        "counts": {
            "shortlisted": len(expected_words),
            "cleared": len(cleared),
            "vetoed": sum(1 for row in results if row["verdict"] == "vetoed"),
            "incomplete": len(incomplete),
        },
        "vetoed_by_check": dict(sorted(veto_counts.items())),
        "unverified_by_check": dict(sorted(unverified_counts.items())),
        "results": results,
    }
    verification["verification_digest"] = _digest(
        {k: v for k, v in verification.items() if k != "verification_digest"}
    )
    return _publish(verification, cleared, Path(output_dir))


def _publish(
    verification: Mapping[str, Any], cleared: Sequence[Mapping[str, Any]], target: Path
) -> dict[str, Any]:
    if target.exists():
        raise SerpVerificationError(f"output directory already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(target.parent)))
    try:
        artifacts: dict[str, Any] = {}
        payloads = (
            ("serp-verification.json", dict(verification)),
            ("cleared-keywords.json", {
                "schema_version": SCHEMA_VERSION,
                "batch_id": verification["batch_id"],
                "ranking_digest": verification["ranking_digest"],
                "verification_digest": verification["verification_digest"],
                "keywords": [row["keyword"] for row in cleared],
            }),
        )
        for name, payload in payloads:
            data = _pretty_json(payload)
            (staging / name).write_bytes(data)
            artifacts[name] = {
                "path": name, "mime": "application/json",
                "size": len(data), "sha256": _bytes_digest(data),
            }
        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "batch_id": verification["batch_id"],
            "stage": "serp_verification",
            "state": "verified",
            "waiting_for": None,
            "generated_at": verification["verified_at"],
            "started_at": verification["verified_at"],
            "finished_at": verification["verified_at"],
            "plan_digest": verification["plan_digest"],
            "rules_digest": verification["rules_digest"],
            "ranking_digest": verification["ranking_digest"],
            "prior_stage_manifest_digest": verification["prior_stage_manifest_digest"],
            "verification_digest": verification["verification_digest"],
            "counts": dict(verification["counts"]),
            "vetoed_by_check": dict(verification["vetoed_by_check"]),
            "unverified_by_check": dict(verification["unverified_by_check"]),
            "adapter_versions": {"serp_verification": SCHEMA_VERSION},
            "output_artifacts": artifacts,
            "artifacts": artifacts,
            "files": sorted([*artifacts, "manifest.json"]),
            "limitations": [
                "offline validation only; the reviewer performs the observation",
                "the CLI computes verdicts but judges nothing itself",
                "any single veto vetoes the keyword",
                "an unverified check withholds clearance and never counts as a pass",
            ],
        }
        manifest["manifest_digest"] = _digest(manifest)
        (staging / "manifest.json").write_bytes(_pretty_json(manifest))
        _publish_staging_directory(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest
