from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional

from .clustering import cluster_scored_candidates
from .gates import (
    DEFAULT_MAXIMUM_REAL,
    DEFAULT_MINIMUM_REAL,
    DataQualityGateError,
    validate_real_batch,
)
from .intake import (
    AdapterContext,
    AdapterError,
    ManualBatchAdapter,
    RedditOAuthSearchAdapter,
    dedupe_and_exclude,
    load_existing_urls,
    normalize_rows,
)
from .models import ScoredSignal, utc_now_iso
from .opportunity import build_cards_from_clusters
from .scoring import score_candidate
from .storage import load_json


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RULES_PATH = PROJECT_ROOT / "config" / "signals.json"
DEFAULT_CLUSTER_RULES_PATH = PROJECT_ROOT / "config" / "cluster_rules.json"
DEFAULT_SOURCES_PATH = PROJECT_ROOT / "config" / "sources.json"
OUTPUT_FILES = (
    "normalized_candidates.json",
    "scored_candidates.json",
    "clusters.json",
    "opportunity_cards.json",
    "opportunity-report.md",
    "review-notes.md",
    "manifest.json",
)
MINIMUM_OUTPUT_CARDS = 5
MAXIMUM_OUTPUT_CARDS = 10


class PipelineError(RuntimeError):
    def __init__(self, message: str, *, stats: Optional[dict[str, Any]] = None) -> None:
        self.stats = stats or {}
        super().__init__(message)


@dataclass(frozen=True)
class RunConfig:
    input: Path
    output_dir: Path
    batch_id: str
    limit: int = 10
    require_real_data: bool = False
    minimum_count: int = DEFAULT_MINIMUM_REAL
    maximum_count: int = DEFAULT_MAXIMUM_REAL
    rules_path: Optional[Path] = None
    cluster_rules_path: Optional[Path] = None
    sources_path: Optional[Path] = None
    adapter: str = "manual"
    subreddit: Optional[str] = None
    query: Optional[str] = None
    existing_paths: tuple[Path, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class RunManifest:
    batch_id: str
    run_at: str
    config: dict[str, Any]
    counts: dict[str, int]
    breakdowns: dict[str, dict[str, int]]
    rejection_summary: tuple[dict[str, Any], ...]
    unclassified: tuple[dict[str, Any], ...]
    output_gate: dict[str, Any]
    files: tuple[str, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "run_at": self.run_at,
            "config": self.config,
            "counts": self.counts,
            "breakdowns": self.breakdowns,
            "rejection_summary": list(self.rejection_summary),
            "unclassified": list(self.unclassified),
            "output_gate": self.output_gate,
            "files": list(self.files),
            "limitations": list(self.limitations),
        }


def run(config: RunConfig) -> RunManifest:
    _validate_run_config(config)
    output_dir = Path(config.output_dir)
    if os.path.lexists(output_dir):
        raise PipelineError(f"output directory already exists; refusing to overwrite: {output_dir}")

    rules_path = config.rules_path or DEFAULT_RULES_PATH
    cluster_rules_path = config.cluster_rules_path or DEFAULT_CLUSTER_RULES_PATH
    sources_path = config.sources_path or DEFAULT_SOURCES_PATH
    rules = _load_config(rules_path, "scoring rules")
    cluster_rules = _load_config(cluster_rules_path, "cluster rules")
    sources = _load_config(sources_path, "sources")
    staging = _create_staging_dir(output_dir)

    try:
        raw_rows = _load_adapter(config)
        normalized = normalize_rows(
            raw_rows,
            batch_id=config.batch_id,
            default_channel="manual-import" if config.adapter == "manual" else "reddit-oauth-search",
            default_source="manual-import" if config.adapter == "manual" else "reddit-oauth-search",
        )
        if normalized.errors:
            stats = {
                "input_count": normalized.input_count,
                "invalid_count": normalized.invalid_count,
                "failure_reasons": list(normalized.errors),
            }
            raise PipelineError("input normalization failed:\n" + "\n".join(normalized.errors), stats=stats)
        normalized_candidates = tuple(sorted(normalized.candidates, key=lambda item: item.url))

        try:
            existing_urls = load_existing_urls(config.existing_paths) if config.existing_paths else set()
        except AdapterError as exc:
            raise PipelineError(str(exc)) from exc
        filtered = dedupe_and_exclude(
            normalized_candidates,
            exclude_patterns=sources.get("exclude_patterns", []),
            existing_urls=existing_urls,
        )
        filtered = replace(
            filtered,
            candidates=tuple(sorted(filtered.candidates, key=lambda item: item.url)),
        )
        if config.require_real_data:
            try:
                validate_real_batch(
                    filtered.candidates,
                    minimum_count=config.minimum_count,
                    maximum_count=config.maximum_count,
                    exclude_patterns=sources.get("exclude_patterns", []),
                    expected_batch_id=config.batch_id,
                )
            except DataQualityGateError as exc:
                stats = _base_counts(normalized.input_count, normalized.invalid_count, filtered)
                stats["failure_reasons"] = list(exc.errors)
                raise PipelineError("real-data gate failed:\n" + str(exc), stats=stats) from exc

        scored = tuple(score_candidate(candidate, rules) for candidate in filtered.candidates)
        clustering = cluster_scored_candidates(scored, cluster_rules)
        review_queue = []
        eligible_clusters = []
        for cluster in clustering.clusters:
            if all(signal.candidate.review_status == "reviewed" for signal in cluster.members):
                eligible_clusters.append(cluster)
            else:
                review_queue.append(
                    {
                        "cluster_id": cluster.cluster_id,
                        "reason": "pending_manual_review",
                        "required": "all cluster members reviewed",
                        "found": cluster.candidate_count,
                        "member_urls": list(cluster.member_urls),
                    }
                )
        cards = build_cards_from_clusters(eligible_clusters, limit=config.limit)
        all_rejected = tuple([*review_queue, *cards.rejected])
        rejection_summary = tuple(
            [*filtered.rejection_summary]
            + [
                {
                    "reason": item["reason"],
                    "count": 1,
                    "cluster_id": item["cluster_id"],
                }
                for item in all_rejected
            ]
        )
        counts = _base_counts(normalized.input_count, normalized.invalid_count, filtered)
        counts.update(
            {
                "scored_count": len(scored),
                "cluster_count": len(clustering.clusters),
                "unclassified_count": len(clustering.unclassified),
                "card_count": len(cards.cards),
                "card_rejected_count": len(all_rejected),
            }
        )
        output_gate = _output_gate(cards.cards)
        manifest = RunManifest(
            batch_id=config.batch_id,
            run_at=utc_now_iso(),
            config=_manifest_config(config, rules_path, cluster_rules_path, sources_path),
            counts=counts,
            breakdowns=_breakdowns(filtered.candidates),
            rejection_summary=rejection_summary,
            unclassified=clustering.unclassified,
            output_gate=output_gate,
            files=OUTPUT_FILES,
            limitations=_limitations(config, clustering, all_rejected),
        )
        _write_outputs(
            staging,
            normalized_candidates,
            scored,
            clustering,
            cards.cards,
            all_rejected,
            manifest,
        )
        if os.path.lexists(output_dir):
            raise PipelineError(f"output directory appeared during run; refusing to overwrite: {output_dir}")
        os.replace(staging, output_dir)
        return manifest
    except PipelineError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise PipelineError(f"run failed before atomic publish: {type(exc).__name__}") from exc


def _validate_run_config(config: RunConfig) -> None:
    if not config.batch_id.strip():
        raise PipelineError("batch_id must not be empty")
    if config.limit < 1:
        raise PipelineError("limit must be at least 1")
    if config.adapter not in {"manual", "reddit-oauth-search"}:
        raise PipelineError(f"unknown adapter: {config.adapter}")


def _load_config(path: Path, label: str) -> dict[str, Any]:
    try:
        value = load_json(Path(path))
    except (OSError, ValueError) as exc:
        raise PipelineError(f"could not read {label}: {Path(path).name}") from exc
    if not isinstance(value, dict):
        raise PipelineError(f"{label} must be a JSON object")
    return value


def _load_adapter(config: RunConfig) -> list[dict[str, Any]]:
    context = AdapterContext(
        input_path=Path(config.input),
        batch_id=config.batch_id,
        limit=config.limit,
        subreddit=config.subreddit,
        query=config.query,
    )
    adapter = ManualBatchAdapter() if config.adapter == "manual" else RedditOAuthSearchAdapter()
    try:
        return adapter.load(context)
    except AdapterError as exc:
        raise PipelineError(str(exc)) from exc


def _create_staging_dir(output_dir: Path) -> Path:
    parent = output_dir.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.staging-", dir=str(parent)))
    except OSError as exc:
        raise PipelineError(f"could not create staging directory beside output: {output_dir}") from exc


def _base_counts(input_count: int, invalid_count: int, filtered: Any) -> dict[str, int]:
    return {
        "input_count": input_count,
        "accepted_count": len(filtered.candidates),
        "duplicate_count": filtered.duplicate_count,
        "excluded_count": filtered.excluded_count,
        "invalid_count": invalid_count,
    }


_BREAKDOWN_KEY_MAX_LENGTH = 120


def _breakdown_key(value: str) -> str:
    # Workbench history receipts cap object keys at 128 chars (a generic
    # anti-abuse limit, not specific to this field); free-text search
    # queries routinely exceed that, so truncate here rather than ask the
    # host to relax a limit meant for every plugin. This is a pure
    # reporting/count breakdown, not used in scoring or card generation, so
    # collisions between two queries sharing a long common prefix are an
    # acceptable precision loss.
    if len(value) <= _BREAKDOWN_KEY_MAX_LENGTH:
        return value
    return f"{value[:_BREAKDOWN_KEY_MAX_LENGTH - 1]}…"


def _breakdowns(candidates: Any) -> dict[str, dict[str, int]]:
    result = {"subreddit": {}, "channel": {}, "query": {}, "access_status": {}}
    for candidate in candidates:
        values = {
            "subreddit": candidate.subreddit or "unknown",
            "channel": candidate.channel or "unknown",
            "query": candidate.original_query or candidate.discovery_method or "unknown",
            "access_status": candidate.access_status or "unknown",
        }
        for group, value in values.items():
            key = _breakdown_key(value)
            result[group][key] = result[group].get(key, 0) + 1
    return {group: dict(sorted(values.items())) for group, values in result.items()}


def _manifest_config(
    config: RunConfig,
    rules_path: Path,
    cluster_rules_path: Path,
    sources_path: Path,
) -> dict[str, Any]:
    return {
        "adapter": config.adapter,
        "input_name": Path(config.input).name,
        "limit": config.limit,
        "require_real_data": config.require_real_data,
        "real_data_acceptance": config.require_real_data
        and config.minimum_count == DEFAULT_MINIMUM_REAL
        and config.maximum_count == DEFAULT_MAXIMUM_REAL,
        "minimum_count": config.minimum_count,
        "maximum_count": config.maximum_count,
        "rules_file": Path(rules_path).name,
        "cluster_rules_file": Path(cluster_rules_path).name,
        "sources_file": Path(sources_path).name,
    }


def _limitations(config: RunConfig, clustering: Any, rejected_cards: Any) -> tuple[str, ...]:
    limitations = []
    if not config.require_real_data:
        limitations.append("real-data gate was not enabled; this run is not a real-data acceptance")
    if config.minimum_count != DEFAULT_MINIMUM_REAL or config.maximum_count != DEFAULT_MAXIMUM_REAL:
        limitations.append("explicit non-default gate bounds were used; this is a fixture/controlled run, not real-data acceptance")
    if clustering.unclassified:
        limitations.append(f"{len(clustering.unclassified)} candidates remain in the unclassified review queue")
    if rejected_cards:
        limitations.append(f"{len(rejected_cards)} clusters remain in the review queue")
    if config.adapter == "reddit-oauth-search":
        limitations.append("OAuth-collected candidates remain review_status=pending until manual review")
    return tuple(limitations)


def _output_gate(cards: tuple[dict[str, Any], ...]) -> dict[str, Any]:
    card_count = len(cards)
    all_cards_have_minimum_evidence = all(
        len(card.get("evidence", ())) >= 3 for card in cards
    )
    reasons: list[str] = []
    if card_count < MINIMUM_OUTPUT_CARDS:
        reasons.append(
            f"card count {card_count} is below minimum {MINIMUM_OUTPUT_CARDS}"
        )
    if card_count > MAXIMUM_OUTPUT_CARDS:
        reasons.append(
            f"card count {card_count} is above maximum {MAXIMUM_OUTPUT_CARDS}"
        )
    if not all_cards_have_minimum_evidence:
        reasons.append("at least one card has fewer than 3 distinct evidence URLs")
    return {
        "passed": not reasons,
        "card_count": card_count,
        "minimum_cards": MINIMUM_OUTPUT_CARDS,
        "maximum_cards": MAXIMUM_OUTPUT_CARDS,
        "all_cards_have_minimum_evidence": all_cards_have_minimum_evidence,
        "reasons": reasons,
    }


def _write_outputs(
    staging: Path,
    normalized: Any,
    scored: tuple[ScoredSignal, ...],
    clustering: Any,
    cards: tuple[dict[str, Any], ...],
    review_queue: tuple[dict[str, Any], ...],
    manifest: RunManifest,
) -> None:
    _write_json(staging / "normalized_candidates.json", [candidate.as_dict() for candidate in normalized])
    _write_json(staging / "scored_candidates.json", [_scored_dict(signal) for signal in scored])
    _write_json(staging / "clusters.json", [cluster.to_dict() for cluster in clustering.clusters])
    _write_json(staging / "opportunity_cards.json", list(cards))
    (staging / "opportunity-report.md").write_text(
        render_opportunity_report(manifest, clustering.clusters, cards), encoding="utf-8"
    )
    (staging / "review-notes.md").write_text(
        render_review_notes(manifest, clustering.unclassified, review_queue), encoding="utf-8"
    )
    _write_json(staging / "manifest.json", manifest.to_dict())


def _scored_dict(signal: ScoredSignal) -> dict[str, Any]:
    return {
        "title": signal.candidate.title,
        "url": signal.candidate.url,
        "subreddit": signal.candidate.subreddit,
        "source": signal.candidate.source,
        "total": signal.total,
        "recommendation": signal.recommendation,
        "matches": signal.matches,
        "candidate": signal.candidate.as_dict(),
    }


def _write_json(path: Path, value: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def render_opportunity_report(manifest: RunManifest, clusters: Any, cards: tuple[dict[str, Any], ...]) -> str:
    lines = [
        f"# Reddit Opportunity Radar - {manifest.batch_id}",
        "",
        f"Run at: {manifest.run_at}",
        f"Candidates accepted: {manifest.counts['accepted_count']}",
        f"Clusters: {manifest.counts['cluster_count']}",
        f"Opportunity cards: {manifest.counts['card_count']}",
        "",
        "## Opportunity Cards",
        "",
    ]
    for card in cards:
        lines.extend(
            [
                f"### {card['title']}",
                "",
                f"- Card: `{card['card_id']}`",
                f"- Target user: {card['target_user']}",
                f"- Workflow: {card['repeated_workflow']}",
                f"- Confidence: {card['confidence']}",
                f"- Evidence count: {len(card['evidence'])}",
                f"- Next action: {card['next_action']}",
                "- Evidence:",
            ]
        )
        for item in card["evidence"]:
            contribution = item.get("signal_contribution", {})
            lines.extend(
                [
                    f"  - URL: {item['url']}",
                    f"    - Subreddit: r/{item.get('subreddit', 'unknown')}",
                    f"    - Channel: {item.get('channel') or 'unknown'}",
                    f"    - Original query: {item.get('original_query') or 'unknown'}",
                    f"    - Discovery method: {item.get('discovery_method') or 'unknown'}",
                    f"    - Batch: {item.get('batch_id') or 'unknown'}",
                    f"    - Review/access: {item.get('review_status') or 'unknown'}/{item.get('access_status') or 'unknown'}",
                    f"    - Candidate summary: {item.get('candidate_summary') or 'unknown'}",
                    f"    - Signal contribution: {json.dumps(contribution, ensure_ascii=False, sort_keys=True)}",
                    f"    - Notes: {item.get('notes') or 'none'}",
                ]
            )
        lines.append("")
    return "\n".join(lines)


def render_review_notes(manifest: RunManifest, unclassified: Any, review_queue: Any = ()) -> str:
    insufficient = [
        item for item in review_queue if item.get("reason") == "insufficient_distinct_evidence"
    ]
    card_limit = [
        item for item in review_queue if item.get("reason") == "card_limit_review_queue"
    ]
    pending = [
        item for item in review_queue if item.get("reason") == "pending_manual_review"
    ]
    lines = [
        f"# Review Notes - {manifest.batch_id}",
        "",
        f"- Input rows: {manifest.counts['input_count']}",
        f"- Accepted rows: {manifest.counts['accepted_count']}",
        f"- Duplicate rows: {manifest.counts['duplicate_count']}",
        f"- Excluded rows: {manifest.counts['excluded_count']}",
        f"- Unclassified queue: {manifest.counts['unclassified_count']}",
        f"- Review queue items: {len(review_queue)}",
        "",
        "## Review Checklist",
        "",
        "- [ ] Confirm each cluster has a coherent persona and repeated workflow.",
        "- [ ] Verify the three or more evidence URLs remain accessible and distinct.",
        "- [ ] Separate repeated pain from willingness-to-pay claims.",
        "- [ ] Record any privacy, compliance, or source-retention concern.",
        "",
        "## Unclassified Review Queue",
        "",
    ]
    lines.extend(f"- [ ] {item['url']}: {item['reason']}" for item in unclassified)
    if not unclassified:
        lines.append("- None")
    lines.extend(["", "## Insufficient Evidence Cluster Queue", ""])
    lines.extend(
        f"- [ ] {item['cluster_id']}: found {item.get('found', 0)} distinct URLs; required {item.get('required', 3)}"
        for item in insufficient
    )
    if not insufficient:
        lines.append("- None")
    lines.extend(["", "## Card Limit Review Queue", ""])
    lines.extend(
        f"- [ ] {item['cluster_id']}: {item.get('found', 0)} members held outside the requested card limit"
        for item in card_limit
    )
    if not card_limit:
        lines.append("- None")
    lines.extend(["", "## Pending Manual Review Queue", ""])
    lines.extend(
        f"- [ ] {item['cluster_id']}: pending_manual_review; {item.get('found', 0)} members remain pending review"
        for item in pending
    )
    if not pending:
        lines.append("- None")
    lines.extend(["", "## Manifest Limitations", ""])
    lines.extend(f"- {item}" for item in manifest.limitations)
    if not manifest.limitations:
        lines.append("- None")
    return "\n".join(lines) + "\n"
