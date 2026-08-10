from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any


def build_review_notes(scored_rows: list[dict[str, Any]], cards: list[dict[str, Any]]) -> str:
    recommendation_counts = Counter(row.get("recommendation", "unknown") for row in scored_rows)
    lines = [
        f"# Reddit Opportunity Radar Review Notes - {date.today().isoformat()}",
        "",
        "## Batch Summary",
        "",
        f"- Candidates reviewed: {len(scored_rows)}",
        f"- Opportunity cards: {len(cards)}",
        "- Recommendation distribution:",
    ]
    for name in sorted(recommendation_counts):
        lines.append(f"  - {name}: {recommendation_counts[name]}")

    lines.extend(
        [
            "",
            "## Candidate Directions",
            "",
        ]
    )
    if cards:
        for card in cards:
            urls = [item.get("url", "") for item in card.get("evidence", []) if item.get("url")]
            lines.extend(
                [
                    f"### {card.get('title', 'Untitled opportunity')}",
                    "",
                    f"- Target user: {card.get('target_user', 'unknown')}",
                    f"- Suggested action: {card.get('next_action', 'collect-more-evidence')}",
                    f"- Evidence count: {len(urls)}",
                    f"- Evidence URLs: {', '.join(urls) if urls else 'none'}",
                    "",
                ]
            )
    else:
        lines.extend(["No opportunity cards were generated for this batch.", ""])

    lines.extend(
        [
            "## Manual Review Checklist",
            "",
            "- [ ] Identify high-score noise caused by generic complaint language.",
            "- [ ] Identify low-score candidates that still show narrow workflow pain.",
            "- [ ] Check that every high-priority card has a working Reddit URL.",
            "- [ ] Check whether each card names a concrete target user and workaround.",
            "- [ ] Flag compliance risks around regulated domains or unapproved data access.",
            "- [ ] Decide whether each card should be discarded, watched, validated, or prototyped.",
            "",
            "## Scoring / Template Observations",
            "",
            "- Observation 1:",
            "- Observation 2:",
            "- Observation 3:",
            "- Observation 4:",
            "- Observation 5:",
            "",
        ]
    )
    return "\n".join(lines)


def write_review_notes(scored_rows: list[dict[str, Any]], cards: list[dict[str, Any]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(build_review_notes(scored_rows, cards), encoding="utf-8")
