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

    if candidate.comments is not None and candidate.comments >= 20:
        total += weights.get("frequency", 1)
        matches.setdefault("frequency", []).append("20+ comments")

    if candidate.score is not None and candidate.score >= 50:
        total += weights.get("evidence_quality", 1)
        matches.setdefault("evidence_quality", []).append("50+ score")

    thresholds = rules.get("thresholds", {})
    review_now = thresholds.get("review_now", 10)
    watch = thresholds.get("watch", 6)

    if total >= review_now:
        recommendation = "review-now"
    elif total >= watch:
        recommendation = "watch"
    else:
        recommendation = "ignore"

    return ScoredSignal(candidate=candidate, total=total, matches=matches, recommendation=recommendation)
