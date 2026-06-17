from __future__ import annotations

from .models import ScoredSignal


def build_opportunity_card(signal: ScoredSignal) -> dict:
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

