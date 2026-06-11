from __future__ import annotations

from .models import CandidatePost, ScoredSignal


def score_candidate(candidate: CandidatePost, rules: dict) -> ScoredSignal:
    text = f"{candidate.title}\n{candidate.text}".lower()
    weights = rules.get("weights", {})
    keywords = rules.get("keywords", {})

    matches: dict[str, list[str]] = {}
    total = 0

    for category, terms in keywords.items():
        found = [term for term in terms if term.lower() in text]
        if found:
            matches[category] = found
            total += weights.get(category, 1) * len(found)

    if candidate.comments >= 20:
        total += weights.get("frequency", 1)
        matches.setdefault("frequency", []).append("20+ comments")

    if candidate.score >= 50:
        total += weights.get("evidence_quality", 1)
        matches.setdefault("evidence_quality", []).append("50+ score")

    if total >= 10:
        recommendation = "review-now"
    elif total >= 6:
        recommendation = "watch"
    else:
        recommendation = "ignore"

    return ScoredSignal(candidate=candidate, total=total, matches=matches, recommendation=recommendation)
