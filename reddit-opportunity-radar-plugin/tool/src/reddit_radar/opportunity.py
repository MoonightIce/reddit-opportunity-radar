from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Iterable

from .clustering import Cluster
from .models import ScoredSignal


class InsufficientEvidenceError(ValueError):
    pass


@dataclass(frozen=True)
class CardBuildResult:
    cards: tuple[dict[str, Any], ...]
    rejected: tuple[dict[str, Any], ...]


def build_opportunity_card(signal: ScoredSignal | Cluster) -> dict:
    if isinstance(signal, Cluster):
        return _build_cluster_card(signal)
    return _build_single_signal_card(signal)


def build_cards_from_clusters(clusters: Iterable[Cluster], limit: int = 10) -> CardBuildResult:
    cards: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    ordered = sorted(clusters, key=lambda item: (-item.aggregate_score, item.cluster_id))
    for cluster in ordered:
        urls = {signal.candidate.url for signal in cluster.members}
        if len(urls) < 3:
            rejected.append(
                {
                    "cluster_id": cluster.cluster_id,
                    "reason": "insufficient_distinct_evidence",
                    "required": 3,
                    "found": len(urls),
                    "member_urls": sorted(urls),
                }
            )
            continue
        if len(cards) >= limit:
            rejected.append(
                {
                    "cluster_id": cluster.cluster_id,
                    "reason": "card_limit_review_queue",
                    "required": "within requested limit",
                    "found": cluster.candidate_count,
                    "member_urls": sorted(urls),
                }
            )
            continue
        cards.append(build_opportunity_card(cluster))
    return CardBuildResult(cards=tuple(cards), rejected=tuple(rejected))


def _build_cluster_card(cluster: Cluster) -> dict[str, Any]:
    evidence = []
    channels: set[str] = set()
    seen_urls: set[str] = set()
    for signal in sorted(cluster.members, key=lambda item: item.candidate.url):
        candidate = signal.candidate
        if candidate.url in seen_urls:
            continue
        seen_urls.add(candidate.url)
        channels.add(candidate.channel or candidate.source or "unknown")
        evidence.append(
            {
                "url": candidate.url,
                "subreddit": candidate.subreddit,
                "candidate_summary": candidate.text[:500],
                "signal_contribution": {
                    "total": signal.total,
                    "matches": signal.matches,
                    "recommendation": signal.recommendation,
                },
                "channel": candidate.channel,
                "source": candidate.source,
                "original_query": candidate.original_query,
                "discovery_method": candidate.discovery_method,
                "batch_id": candidate.batch_id,
                "review_status": candidate.review_status,
                "access_status": candidate.access_status,
                "signal": _primary_signal(set(signal.matches)),
                "notes": f"Matched {', '.join(sorted(signal.matches)) or 'cluster workflow'}; score {signal.total}.",
            }
        )
    if len({item["url"] for item in evidence}) < 3:
        raise InsufficientEvidenceError(
            f"cluster {cluster.cluster_id} requires at least 3 distinct evidence URLs"
        )

    workflow = _cluster_workflows(cluster)
    problem = _cluster_problems(cluster)
    confidence_value = _confidence_value(cluster, len(channels))
    confidence = "high" if confidence_value >= 0.75 else "medium" if confidence_value >= 0.5 else "low"
    card_id = f"card-{hashlib.sha256(cluster.cluster_id.encode('utf-8')).hexdigest()[:12]}"
    target_user = _target_user(cluster.persona_family)
    dimensions: dict[str, int] = {}
    for signal in cluster.members:
        for name, matches in signal.matches.items():
            dimensions[name] = dimensions.get(name, 0) + len(matches)
    workaround_terms = _workaround_terms(cluster)
    return {
        "card_id": card_id,
        "cluster_id": cluster.cluster_id,
        "title": f"{target_user}: {workflow.replace('_', ' ')}",
        "target_user": target_user,
        "problem_category": workflow,
        "recommendation": "review-now",
        "repeated_workflow": workflow,
        "user_voice": next((signal.candidate.text[:280] for signal in cluster.members if signal.candidate.text), "Short reviewer summaries are required before real-data acceptance."),
        "core_pain": f"{target_user.title()} repeatedly report friction in {workflow.replace('_', ' ')}.",
        "current_workaround": " and ".join(workaround_terms) or "Existing manual process; details require review.",
        "unmet_need": f"A focused way to reduce {workflow.replace('_', ' ')}"
        + (f" and {problem.replace('_', ' ')}." if problem else "."),
        "mvp_hypothesis": f"A narrow {workflow.replace('_', ' ')} workflow for {target_user} can be validated before building a broader platform.",
        "risks": [
            "Evidence is repeated user pain, not proof of willingness to pay.",
            "Source access, retention, and Reddit terms remain bounded by the approved data path.",
            "The workflow may be better served by an existing tool or service.",
        ],
        "solution_angles": {
            "ai": "Summarize reviewed evidence and prepare validation questions.",
            "agent": "Monitor approved sources and keep the review queue traceable.",
            "website_tool": "Provide a narrow workflow surface around the repeated pain.",
        },
        "alternatives": ["Current manual process", "Existing workflow tool"],
        "validation_questions": [
            "Who experiences this workflow most often?",
            "How frequently does it happen?",
            "What is the current workaround?",
            "What would make the user switch?",
            "Would the user pay, and how much?",
        ],
        "confidence": confidence,
        "confidence_score": round(confidence_value, 3),
        "score": {
            "total": cluster.aggregate_score,
            "dimensions": dimensions,
        },
        "score_breakdown": {
            "aggregate_score": cluster.aggregate_score,
            "candidate_count": cluster.candidate_count,
            "evidence_count": len(evidence),
            "source_count": len(channels),
        },
        "next_action": "interview" if confidence in {"high", "medium"} and workaround_terms else "collect-more-evidence",
        "evidence": evidence,
    }


def _cluster_workflows(cluster: Cluster) -> str:
    if cluster.primary_workflow:
        return cluster.primary_workflow
    values = [tag.removeprefix("workflow:") for tag in cluster.matched_tags if tag.startswith("workflow:")]
    return values[0] if values else "unclassified workflow"


def _target_user(persona_family: str) -> str:
    if persona_family.startswith("subreddit:"):
        return f"r/{persona_family.removeprefix('subreddit:')}"
    if persona_family.startswith("persona:"):
        return persona_family.removeprefix("persona:").replace("_", " ")
    return persona_family.replace("_", " ")


def _cluster_problems(cluster: Cluster) -> str:
    values = [tag.removeprefix("problem:") for tag in cluster.matched_tags if tag.startswith("problem:")]
    return "+".join(values)


def _workaround_terms(cluster: Cluster) -> list[str]:
    terms: set[str] = set()
    for signal in cluster.members:
        terms.update(signal.matches.get("workflow_signal", []))
        terms.update(signal.matches.get("feasibility", []))
    return sorted(terms)[:4]


def _confidence_value(cluster: Cluster, channel_count: int) -> float:
    evidence_factor = min(cluster.candidate_count / 5, 1.0)
    source_factor = min(channel_count / 2, 1.0)
    signal_factor = min(cluster.aggregate_score / max(cluster.candidate_count * 10, 1), 1.0)
    return 0.35 * evidence_factor + 0.25 * source_factor + 0.40 * signal_factor


def _build_single_signal_card(signal: ScoredSignal) -> dict:
    candidate = signal.candidate
    match_keys = set(signal.matches)

    problem_category = "workflow"
    if "paying_signal" in match_keys:
        problem_category = "paid-workflow"
    elif "alternative_dissatisfaction" in match_keys:
        problem_category = "tool-dissatisfaction"
    elif "pain_intensity" in match_keys:
        problem_category = "pain"

    next_action = "collect-more-evidence"
    if signal.recommendation == "review-now":
        next_action = "interview"
    elif signal.recommendation == "ignore":
        next_action = "discard"

    return {
        "title": candidate.title,
        "target_user": candidate.subreddit or "unknown",
        "problem_category": problem_category,
        "recommendation": signal.recommendation,
        "confidence": _confidence(signal.total),
        "evidence": [
            {
                "url": candidate.url,
                "subreddit": candidate.subreddit,
                "access_status": candidate.access_status,
                "signal": _primary_signal(match_keys),
                "notes": f"Matched {', '.join(sorted(match_keys)) or 'no configured signals'}",
            }
        ],
        "user_voice": candidate.text[:280],
        "core_pain": _summarize_pain(signal),
        "current_workaround": _summarize_workaround(signal),
        "unmet_need": _summarize_unmet_need(signal),
        "mvp_hypothesis": _summarize_mvp(signal),
        "solution_angles": {
            "ai": "Summarize evidence and draft follow-up questions for manual validation.",
            "agent": "Monitor configured sources, score candidates, and prepare review queues.",
            "website_tool": "Provide a focused workflow or dashboard for the repeated pain.",
        },
        "alternatives": _alternatives(signal),
        "risks": [
            "Evidence may be anecdotal until repeated across multiple threads.",
            "Reddit data usage must stay within approved access and retention rules.",
            "Payment intent requires direct validation outside Reddit.",
        ],
        "validation_questions": [
            "How often does this problem happen?",
            "What does the user do today?",
            "Which existing tool is failing and why?",
            "Would the user pay for a focused fix?",
            "Can the first version be built in 1-2 weeks?",
        ],
        "score": {
            "total": signal.total,
            "dimensions": {name: len(values) for name, values in signal.matches.items()},
        },
        "next_action": next_action,
    }


def _confidence(total: int) -> str:
    if total >= 14:
        return "high"
    if total >= 8:
        return "medium"
    return "low"


def _primary_signal(match_keys: set[str]) -> str:
    if "pain_intensity" in match_keys:
        return "pain"
    if "alternative_dissatisfaction" in match_keys:
        return "alternative_dissatisfaction"
    if "paying_signal" in match_keys:
        return "paying_signal"
    if "urgency" in match_keys:
        return "urgency"
    return "workflow"


def _summarize_pain(signal: ScoredSignal) -> str:
    matched = signal.matches.get("pain_intensity", [])
    if matched:
        return f"User language indicates pain: {', '.join(matched)}."
    return "Pain is not explicit yet; collect more context before treating this as a strong opportunity."


def _summarize_workaround(signal: ScoredSignal) -> str:
    matched = signal.matches.get("workflow_signal", []) + signal.matches.get("feasibility", [])
    if matched:
        return f"Current workaround appears workflow-heavy: {', '.join(sorted(set(matched)))}."
    return "Current workaround is unclear from the available candidate record."


def _summarize_unmet_need(signal: ScoredSignal) -> str:
    matched = signal.matches.get("alternative_dissatisfaction", [])
    if matched:
        return f"Existing alternatives may be unsatisfying: {', '.join(matched)}."
    return "Unmet need requires manual review and corroborating evidence."


def _summarize_mvp(signal: ScoredSignal) -> str:
    if signal.recommendation == "review-now":
        return "Build a narrow workflow tool around the repeated pain and validate with 3-5 similar examples."
    if signal.recommendation == "watch":
        return "Collect more examples before defining a product surface."
    return "Do not build yet; the evidence is too weak."


def _alternatives(signal: ScoredSignal) -> list[str]:
    if "spreadsheet" in signal.matches.get("workflow_signal", []):
        return ["Spreadsheet"]
    if signal.matches.get("alternative_dissatisfaction"):
        return ["Existing SaaS/tool mentioned by user"]
    return ["Unknown"]
