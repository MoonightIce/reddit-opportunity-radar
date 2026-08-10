from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any


def build_collection_plan(sources: dict[str, Any], target_count: int = 30) -> list[dict[str, Any]]:
    subreddits = [
        item
        for item in sources.get("subreddits", [])
        if item.get("priority") == "high"
    ]
    if not subreddits:
        subreddits = list(sources.get("subreddits", []))

    selected = subreddits[: max(1, min(len(subreddits), 5))]
    base = target_count // len(selected)
    remainder = target_count % len(selected)
    theme_keywords = sources.get("theme_keywords", [])[:6]

    plan = []
    for index, item in enumerate(selected):
        count = base + (1 if index < remainder else 0)
        themes = item.get("themes", [])
        search_terms = list(dict.fromkeys([*themes, *theme_keywords]))[:6]
        prompts = [
            f"site:reddit.com/r/{item['name']} \"{term}\""
            for term in search_terms
        ]
        plan.append(
            {
                "subreddit": item["name"],
                "target_count": count,
                "themes": themes,
                "persona": item.get("persona", ""),
                "search_prompts": prompts,
            }
        )

    return plan


def render_collection_plan(plan: list[dict[str, Any]]) -> str:
    lines = [
        f"# Reddit Candidate Collection Plan - {date.today().isoformat()}",
        "",
        "Collect only reviewed Reddit URLs, titles, subreddit names, public score/comment counts when visible, and short reviewer summaries.",
        "Do not copy long post bodies or comment threads into the candidate file.",
        "",
        "## Targets",
        "",
    ]
    for item in plan:
        lines.extend(
            [
                f"### r/{item['subreddit']}",
                "",
                f"- Target candidates: {item['target_count']}",
                f"- Persona: {item.get('persona') or 'unknown'}",
                f"- Themes: {', '.join(item.get('themes', [])) or 'none'}",
                "- Search prompts:",
            ]
        )
        for prompt in item.get("search_prompts", []):
            lines.append(f"  - `{prompt}`")
        lines.append("")

    lines.extend(
        [
            "## Candidate Intake Fields",
            "",
            "- `title`",
            "- `url`",
            "- `subreddit`",
            "- `text`: one-sentence reviewer summary",
            "- `score`: public score if visible, otherwise 0",
            "- `comments`: public comment count if visible, otherwise 0",
            "",
            "After collection, import and validate:",
            "",
            "```bash",
            "python3 -m src.reddit_radar.cli import-candidates --input <reviewed-candidates.csv> --output data/raw/candidates.json",
            "python3 -m src.reddit_radar.cli validate-candidates --input data/raw/candidates.json",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def write_collection_plan(plan: list[dict[str, Any]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_collection_plan(plan), encoding="utf-8")
