from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

from .storage import load_json, write_json


FORMAL_ACTIONS = frozenset({"discard", "collect-more-evidence", "validate", "prototype"})
LEGACY_ACTIONS = FORMAL_ACTIONS | {"watch"}
VALIDATION_ACTIONS = frozenset({"validate", "prototype"})
SCORE_DIMENSIONS = (
    "pain",
    "feasibility",
    "distribution",
    "monetization",
    "personal_interest",
    "technical_fit",
    "evidence_quality",
    "compliance_risk",
)
ASSESSMENTS = frozenset({"coherent", "needs_split", "needs_merge"})
OBSERVATION_TYPES = frozenset({"scoring", "clustering", "template", "channel"})
ACTION_ORDER = {
    "discard": 0,
    "collect-more-evidence": 1,
    "validate": 2,
    "prototype": 3,
}
MARKET_VALIDATION_STATUSES = frozenset({"pending", "unverifiable", "failed", "passed"})
SERP_INTENT_CLASSIFICATIONS = frozenset(
    {"transactional", "commercial", "mixed", "informational", "ambiguous"}
)


class ReviewDecisionError(ValueError):
    pass


@dataclass(frozen=True)
class ReviewResult:
    passed: bool
    errors: tuple[str, ...]
    normalized_decisions: tuple[dict[str, Any], ...]
    selected_card_ids: tuple[str, ...]
    score_totals: dict[str, int]
    observations_count: int
    observations: tuple[dict[str, Any], ...]
    coverage: dict[str, Any]
    calibration: dict[str, Any]

    def to_summary_dict(self, *, batch_id: str) -> dict[str, Any]:
        return {
            "batch_id": batch_id,
            "gate_passed": self.passed,
            "coverage": self.coverage,
            "selected_card_ids": list(self.selected_card_ids),
            "score_totals": self.score_totals,
            "observations_count": self.observations_count,
            "observations": list(self.observations),
            "calibration": self.calibration,
            "errors": list(self.errors),
        }


def validate_review(
    cards: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    observations: list[dict[str, Any]],
) -> ReviewResult:
    """Validate a complete structured review without trusting caller totals."""
    errors: list[str] = []
    cards_by_id: dict[str, dict[str, Any]] = {}
    duplicate_card_ids: list[str] = []
    for index, card in enumerate(cards, start=1):
        card_id = _text(card.get("card_id"))
        if not card_id:
            errors.append(f"Card row {index} is missing card_id.")
            continue
        if card_id in cards_by_id:
            duplicate_card_ids.append(card_id)
        cards_by_id[card_id] = card
    if duplicate_card_ids:
        errors.append(f"duplicate card_id values: {sorted(set(duplicate_card_ids))}")

    decisions_by_id: dict[str, dict[str, Any]] = {}
    duplicate_decision_ids: list[str] = []
    for index, decision in enumerate(decisions, start=1):
        card_id = _text(decision.get("card_id"))
        if not card_id:
            if _text(decision.get("title")):
                errors.append(f"Decision row {index} is title-only; missing card_id is required.")
            else:
                errors.append(f"Decision row {index} is missing card_id.")
            continue
        if card_id in decisions_by_id:
            duplicate_decision_ids.append(card_id)
        decisions_by_id[card_id] = decision
    if duplicate_decision_ids:
        errors.append(f"duplicate decision card_id values: {sorted(set(duplicate_decision_ids))}")

    card_ids = set(cards_by_id)
    decision_ids = set(decisions_by_id)
    missing = sorted(card_ids - decision_ids)
    extra = sorted(decision_ids - card_ids)
    coverage = {
        "cards": len(cards_by_id),
        "decisions": len(decisions),
        "missing": missing,
        "extra": extra,
        "duplicate": sorted(set(duplicate_decision_ids)),
    }
    if missing:
        errors.append(f"missing card decisions: {missing}")
    if extra:
        errors.append(f"extra card decisions: {extra}")

    normalized: list[dict[str, Any]] = []
    score_totals: dict[str, int] = {}
    downward_overrides = 0
    for card_id in sorted(card_ids & decision_ids):
        decision = decisions_by_id[card_id]
        card = cards_by_id[card_id]
        normalized_decision, decision_errors, total, was_downward = _validate_decision(
            card, decision
        )
        errors.extend(decision_errors)
        if total is not None:
            score_totals[card_id] = total
        if was_downward:
            downward_overrides += 1
        if normalized_decision is not None:
            normalized.append(normalized_decision)

    observation_errors = _validate_observations(observations)
    errors.extend(observation_errors)
    selected_card_ids = tuple(
        card_id
        for card_id in sorted(decisions_by_id)
        if _text(decisions_by_id[card_id].get("action")) in VALIDATION_ACTIONS
    )
    if not 1 <= len(selected_card_ids) <= 3:
        errors.append(
            f"selected action count must be between 1 and 3; found {len(selected_card_ids)}"
        )

    calibration = {
        "score_bands": {
            "discard": "0-8",
            "collect-more-evidence": "9-13",
            "validate": "14-18",
            "prototype": "19-24",
        },
        "downward_override_count": downward_overrides,
        "upward_override_policy": "rejected",
        "personal_interest_default": "1 when owner preference is unknown",
        "post_hoc_rule_changes": "none",
    }
    return ReviewResult(
        passed=not errors,
        errors=tuple(errors),
        normalized_decisions=tuple(normalized),
        selected_card_ids=selected_card_ids,
        score_totals=dict(sorted(score_totals.items())),
        observations_count=len(observations) if isinstance(observations, list) else 0,
        observations=tuple(
            dict(observation)
            for observation in observations
            if isinstance(observation, dict)
        ) if isinstance(observations, list) else tuple(),
        coverage=coverage,
        calibration=calibration,
    )


def _validate_decision(
    card: dict[str, Any],
    decision: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[str], int | None, bool]:
    card_id = _text(card.get("card_id"))
    errors: list[str] = []
    action = _text(decision.get("action"))
    if action not in FORMAL_ACTIONS:
        if action == "watch":
            errors.append(f"card {card_id}: legacy action 'watch' is not accepted by the formal Gate")
        else:
            errors.append(f"card {card_id}: invalid action {action!r}")

    decision_cluster_id = _text(decision.get("cluster_id"))
    card_cluster_id = _text(card.get("cluster_id"))
    if not decision_cluster_id:
        errors.append(f"card {card_id}: missing cluster_id")
    elif decision_cluster_id != card_cluster_id:
        errors.append(
            f"card {card_id}: cluster_id mismatch; expected {card_cluster_id!r}, found {decision_cluster_id!r}"
        )

    rationale = _text(decision.get("rationale"))
    if len(rationale) < 20:
        errors.append(f"card {card_id}: rationale must be specific and non-empty")
    reviewed_at = _text(decision.get("reviewed_at"))
    if not _timezone_aware(reviewed_at):
        errors.append(f"card {card_id}: reviewed_at must be timezone-aware ISO-8601")
    if not _text(decision.get("reviewer")):
        errors.append(f"card {card_id}: reviewer is required")

    cluster_assessment = decision.get("cluster_assessment")
    if not isinstance(cluster_assessment, dict):
        errors.append(f"card {card_id}: cluster_assessment is required")
    else:
        assessment = _text(cluster_assessment.get("assessment"))
        if assessment not in ASSESSMENTS:
            errors.append(f"card {card_id}: invalid cluster assessment {assessment!r}")
        if len(_text(cluster_assessment.get("rationale"))) < 10:
            errors.append(f"card {card_id}: cluster assessment rationale is required")
        if not isinstance(cluster_assessment.get("false_merge_urls"), list):
            errors.append(f"card {card_id}: false_merge_urls must be a list")
        if not isinstance(cluster_assessment.get("missed_merge_cluster_ids"), list):
            errors.append(f"card {card_id}: missed_merge_cluster_ids must be a list")

    evidence_assessment = decision.get("evidence_assessment")
    if not isinstance(evidence_assessment, dict):
        errors.append(f"card {card_id}: evidence_assessment is required")
    else:
        independent_count = evidence_assessment.get("independent_url_count")
        if not isinstance(independent_count, int) or isinstance(independent_count, bool) or independent_count < 0:
            errors.append(f"card {card_id}: independent_url_count must be a non-negative integer")
        for field in ("specific_workflow", "workaround_present", "buyer_signal", "payment_signal"):
            if not isinstance(evidence_assessment.get(field), bool):
                errors.append(f"card {card_id}: evidence_assessment.{field} must be boolean")
        for field in ("counterevidence", "risks"):
            value = evidence_assessment.get(field)
            if not isinstance(value, list) or not all(_text(item) for item in value):
                errors.append(f"card {card_id}: evidence_assessment.{field} must be a non-empty-text list")

    scorecard = decision.get("scorecard")
    total: int | None = None
    if not isinstance(scorecard, dict):
        errors.append(f"card {card_id}: scorecard is required")
    else:
        missing_dimensions = [name for name in SCORE_DIMENSIONS if name not in scorecard]
        if missing_dimensions:
            errors.append(f"card {card_id}: scorecard missing dimensions {missing_dimensions}")
        values: list[int] = []
        for name in SCORE_DIMENSIONS:
            value = scorecard.get(name)
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 3:
                errors.append(f"card {card_id}: scorecard.{name} must be an integer from 0 to 3")
            else:
                values.append(value)
        if len(values) == len(SCORE_DIMENSIONS):
            total = sum(values)
            if scorecard.get("personal_interest") == 1:
                explanation = f"{rationale} {_text(decision.get('next_validation_reason'))}".lower()
                if "owner preference unknown" not in explanation:
                    errors.append(
                        f"card {card_id}: personal_interest=1 requires 'owner preference unknown' explanation"
                    )

    overrides = decision.get("overrides", {})
    if not isinstance(overrides, dict):
        errors.append(f"card {card_id}: overrides must be an object")
        overrides = {}
    next_reason = _text(decision.get("next_validation_reason"))
    if len(next_reason) < 10:
        errors.append(f"card {card_id}: next_validation_reason is required")

    errors.extend(_prototype_market_validation_errors(card_id, decision))

    was_downward = False
    if total is not None and action in FORMAL_ACTIONS:
        expected_action = _band_action(total)
        if ACTION_ORDER[action] > ACTION_ORDER[expected_action]:
            errors.append(
                f"card {card_id}: upward override from {expected_action} to {action} is not allowed"
            )
        elif ACTION_ORDER[action] < ACTION_ORDER[expected_action]:
            override_reason = _text(overrides.get("reason"))
            if _text(overrides.get("direction")) != "downward" or not override_reason:
                errors.append(
                    f"card {card_id}: downward override requires direction=downward and a reason"
                )
            else:
                was_downward = True

    normalized = None
    if total is not None:
        normalized = dict(decision)
        normalized["card_id"] = card_id
        normalized["cluster_id"] = card_cluster_id
        normalized["scorecard"] = {
            name: scorecard[name] for name in SCORE_DIMENSIONS
        }
        normalized["scorecard"]["total"] = total
    return normalized, errors, total, was_downward


def _validate_observations(observations: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    if not isinstance(observations, list) or len(observations) < 5:
        return ["at least 5 observations are required"]
    for index, observation in enumerate(observations, start=1):
        if not isinstance(observation, dict):
            errors.append(f"observation {index} must be an object")
            continue
        if _text(observation.get("type")) not in OBSERVATION_TYPES:
            errors.append(f"observation {index} has invalid type")
        for field in ("finding", "evidence_ref"):
            value = observation.get(field)
            if not value or (isinstance(value, list) and not all(_text(item) for item in value)):
                errors.append(f"observation {index} requires {field}")
        if not (_text(observation.get("proposed_change")) or _text(observation.get("decision"))):
            errors.append(f"observation {index} requires proposed_change or decision")
    return errors


def _band_action(total: int) -> str:
    if total <= 8:
        return "discard"
    if total <= 13:
        return "collect-more-evidence"
    if total <= 18:
        return "validate"
    return "prototype"


def _prototype_market_validation_errors(card_id: str, decision: dict[str, Any]) -> list[str]:
    if _text(decision.get("action")) != "prototype":
        return []

    prefix = f"card {card_id}: prototype requires passed market validation"
    market = decision.get("market_validation")
    if not isinstance(market, dict):
        return [f"{prefix}; market_validation is missing"]

    errors: list[str] = []
    status = _text(market.get("status"))
    if status not in MARKET_VALIDATION_STATUSES:
        errors.append(f"{prefix}; invalid status {status!r}")
    elif status != "passed":
        errors.append(f"{prefix}; status is {status!r}")

    preregistration = market.get("preregistration")
    if not isinstance(preregistration, dict):
        errors.append(f"{prefix}; preregistration is missing")
    else:
        for field in ("keyword_cluster", "target_market", "business_model", "pass_threshold"):
            if not _text(preregistration.get(field)):
                errors.append(f"{prefix}; preregistration.{field} is required")
        if not _timezone_aware(_text(preregistration.get("registered_at"))):
            errors.append(f"{prefix}; preregistration.registered_at must be timezone-aware ISO-8601")

    for metric_name in ("search_volume", "kd", "cpc"):
        metric = market.get(metric_name)
        if not isinstance(metric, dict):
            errors.append(f"{prefix}; {metric_name} evidence is missing")
            continue
        value = metric.get("value")
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            errors.append(f"{prefix}; {metric_name}.value must be a non-negative number")
        for field in ("keyword", "provider", "country", "device"):
            if not _text(metric.get(field)):
                errors.append(f"{prefix}; {metric_name}.{field} is required")
        if not _timezone_aware(_text(metric.get("observed_at"))):
            errors.append(f"{prefix}; {metric_name}.observed_at must be timezone-aware ISO-8601")
        if metric_name == "cpc" and not _text(metric.get("currency")):
            errors.append(f"{prefix}; cpc.currency is required")

    serp = market.get("serp_commercial_intent")
    if not isinstance(serp, dict):
        errors.append(f"{prefix}; serp_commercial_intent evidence is missing")
    else:
        if serp.get("manual_review") is not True:
            errors.append(f"{prefix}; serp_commercial_intent.manual_review must be true")
        for field in ("query", "locale"):
            if not _text(serp.get(field)):
                errors.append(f"{prefix}; serp_commercial_intent.{field} is required")
        classification = _text(serp.get("classification"))
        if classification not in SERP_INTENT_CLASSIFICATIONS:
            errors.append(
                f"{prefix}; invalid SERP intent classification {classification!r}"
            )
        if not _timezone_aware(_text(serp.get("observed_at"))):
            errors.append(
                f"{prefix}; serp_commercial_intent.observed_at must be timezone-aware ISO-8601"
            )
    return errors


def _timezone_aware(value: str) -> bool:
    if not value:
        return False
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def select_cards_for_validation(cards: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Legacy title-based selector retained for non-formal callers only."""
    decisions_by_title: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    for index, decision in enumerate(decisions, start=1):
        title = _text(decision.get("title"))
        action = _text(decision.get("action"))
        if not title:
            errors.append(f"Decision row {index} is missing title.")
        if action not in LEGACY_ACTIONS:
            errors.append(f"Decision row {index} has invalid action {action!r}; expected one of {sorted(LEGACY_ACTIONS)}.")
        if action == "prototype":
            errors.extend(_prototype_market_validation_errors(title or f"row-{index}", decision))
        if title:
            decisions_by_title[title] = decision

    if errors:
        raise ReviewDecisionError("\n".join(errors))

    selected: list[dict[str, Any]] = []
    for card in cards:
        title = _text(card.get("title"))
        decision = decisions_by_title.get(title)
        if not decision:
            continue
        if decision["action"] in VALIDATION_ACTIONS:
            enriched = dict(card)
            enriched["review_action"] = decision["action"]
            enriched["review_notes"] = _text(decision.get("notes"))
            selected.append(enriched)

    return selected


def write_decision_template(cards: list[dict[str, Any]], output_path: Path) -> None:
    rows = []
    for card in cards:
        rows.append(
            {
                "card_id": card.get("card_id", ""),
                "cluster_id": card.get("cluster_id", ""),
                "action": "",
                "rationale": "",
                "reviewed_at": "",
                "reviewer": "",
                "cluster_assessment": {
                    "assessment": "",
                    "rationale": "",
                    "false_merge_urls": [],
                    "missed_merge_cluster_ids": [],
                },
                "evidence_assessment": {
                    "independent_url_count": None,
                    "specific_workflow": None,
                    "workaround_present": None,
                    "buyer_signal": None,
                    "payment_signal": None,
                    "counterevidence": [],
                    "risks": [],
                },
                "scorecard": {dimension: None for dimension in SCORE_DIMENSIONS},
                "market_validation": {
                    "status": "pending",
                    "preregistration": {
                        "keyword_cluster": "",
                        "target_market": "",
                        "business_model": "",
                        "pass_threshold": "",
                        "registered_at": "",
                    },
                    "search_volume": {},
                    "kd": {},
                    "cpc": {},
                    "serp_commercial_intent": {},
                },
                "overrides": {},
                "next_validation_reason": "",
            }
        )
    write_json(output_path, rows)


def load_selected_cards(cards_path: Path, decisions_path: Path) -> list[dict[str, Any]]:
    cards = load_json(cards_path)
    payload = load_json(decisions_path)
    decisions = payload.get("decisions", []) if isinstance(payload, dict) else payload
    if any(_text(item.get("card_id")) for item in decisions if isinstance(item, dict)):
        decisions_by_id = {
            _text(item.get("card_id")): item
            for item in decisions
            if isinstance(item, dict) and _text(item.get("card_id"))
        }
        selected: list[dict[str, Any]] = []
        for card in cards:
            decision = decisions_by_id.get(_text(card.get("card_id")))
            if decision and _text(decision.get("action")) in VALIDATION_ACTIONS:
                market_errors = _prototype_market_validation_errors(
                    _text(card.get("card_id")), decision
                )
                if market_errors:
                    raise ReviewDecisionError("\n".join(market_errors))
                enriched = dict(card)
                enriched["review_action"] = decision["action"]
                enriched["review_notes"] = _text(decision.get("rationale"))
                selected.append(enriched)
        return selected
    return select_cards_for_validation(cards, decisions)


def write_review_outputs(
    cards: list[dict[str, Any]],
    result: ReviewResult,
    output_dir: Path,
) -> Path:
    """Publish the accepted review result as one non-overwriting directory."""
    if not result.passed:
        raise ReviewDecisionError("cannot publish a failed review Gate")

    output_dir = Path(output_dir)
    parent = output_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(output_dir):
        raise ReviewDecisionError(
            f"review output directory already exists; refusing to overwrite: {output_dir}"
        )

    batch_id = _infer_batch_id(cards)
    staging = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.staging-", dir=str(parent)))
    try:
        normalized_decisions = sorted(
            result.normalized_decisions,
            key=lambda item: _text(item.get("card_id")),
        )
        write_json(staging / "review-decisions.json", normalized_decisions)
        write_json(staging / "review-summary.json", result.to_summary_dict(batch_id=batch_id))
        (staging / "review-summary.md").write_text(
            _render_review_summary(result, batch_id=batch_id),
            encoding="utf-8",
        )

        if os.path.lexists(output_dir):
            raise ReviewDecisionError(
                f"review output directory appeared during publish; refusing to overwrite: {output_dir}"
            )
        os.replace(staging, output_dir)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise
    return output_dir


def _infer_batch_id(cards: list[dict[str, Any]]) -> str:
    batch_ids: set[str] = set()
    for card in cards:
        for evidence in card.get("evidence", []):
            if isinstance(evidence, dict) and _text(evidence.get("batch_id")):
                batch_ids.add(_text(evidence.get("batch_id")))
        if _text(card.get("batch_id")):
            batch_ids.add(_text(card.get("batch_id")))
    if len(batch_ids) == 1:
        return next(iter(batch_ids))
    if not batch_ids:
        return "unknown"
    return "mixed"


def _render_review_summary(result: ReviewResult, *, batch_id: str) -> str:
    lines = [
        "# Structured Review Summary",
        "",
        f"- Batch: `{batch_id}`",
        f"- Gate passed: `{str(result.passed).lower()}`",
        f"- Coverage: `{result.coverage['decisions']}/{result.coverage['cards']}`",
        f"- Selected cards: `{', '.join(result.selected_card_ids)}`",
        f"- Observations: `{result.observations_count}`",
        "",
        "## Score totals",
        "",
    ]
    for card_id, total in sorted(result.score_totals.items()):
        lines.append(f"- `{card_id}`: {total}")
    lines.extend(
        [
            "",
            "## Decisions",
            "",
        ]
    )
    decisions_by_id = {
        _text(decision.get("card_id")): decision
        for decision in result.normalized_decisions
    }
    for card_id in sorted(decisions_by_id):
        decision = decisions_by_id[card_id]
        lines.append(
            f"- `{card_id}`: `{decision.get('action')}` ({decision.get('scorecard', {}).get('total')}); "
            f"{_text(decision.get('rationale'))}"
        )
    lines.extend(
        [
            "",
            "## Structured observations",
            "",
        ]
    )
    for observation in result.observations:
        evidence_ref = observation.get("evidence_ref", "")
        change = observation.get("proposed_change") or observation.get("decision")
        lines.append(
            f"- `{observation.get('type')}`: {_text(observation.get('finding'))} "
            f"Evidence: `{evidence_ref}`. Decision/change: {_text(change)}"
        )
    lines.extend(
        [
            "",
            "## Calibration",
            "",
            f"- Downward overrides: `{result.calibration['downward_override_count']}`",
            "- Upward overrides: rejected by the Gate",
            "- Personal interest: defaulted to 1 where owner preference is unknown",
            "- Post-hoc rule changes: none",
        ]
    )
    if result.errors:
        lines.extend(["", "## Gate errors", "", *[f"- {error}" for error in result.errors]])
    return "\n".join(lines) + "\n"
