from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .storage import load_json


MIN_REAL_CANDIDATES = 30
PLACEHOLDER_URL_MARKERS = (
    "/example/",
    "example.com",
    "/comments/post_id/",
)


class CandidateValidationError(ValueError):
    pass


@dataclass(frozen=True)
class CandidateValidationResult:
    candidate_count: int
    subreddit_count: int


def validate_candidate_file(path: Path, minimum_count: int = MIN_REAL_CANDIDATES) -> CandidateValidationResult:
    return validate_candidate_rows(load_json(path), minimum_count)


def validate_candidate_rows(rows: list[dict[str, Any]], minimum_count: int = MIN_REAL_CANDIDATES) -> CandidateValidationResult:
    errors: list[str] = []
    if len(rows) < minimum_count:
        errors.append(f"Expected at least {minimum_count} candidate rows, found {len(rows)}.")

    subreddits: set[str] = set()
    for index, row in enumerate(rows, start=1):
        title = str(row.get("title", "")).strip()
        url = str(row.get("url", "")).strip()
        subreddit = str(row.get("subreddit", "")).strip().removeprefix("r/")
        text = str(row.get("text", "")).strip()

        if not title:
            errors.append(f"Row {index} is missing title.")
        if not subreddit:
            errors.append(f"Row {index} is missing subreddit.")
        else:
            subreddits.add(subreddit.lower())
        if not text:
            errors.append(f"Row {index} is missing a short reviewer summary in text.")
        if len(text) > 500:
            errors.append(f"Row {index} text should be a short reviewer summary, not a long content dump.")
        if not _is_reddit_url(url):
            errors.append(f"Row {index} must use a Reddit URL.")
        if _looks_placeholder_url(url):
            errors.append(f"Row {index} appears to use a placeholder URL.")

    if errors:
        raise CandidateValidationError("\n".join(errors))

    return CandidateValidationResult(candidate_count=len(rows), subreddit_count=len(subreddits))


def _is_reddit_url(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    return parsed.scheme in {"http", "https"} and (host == "reddit.com" or host.endswith(".reddit.com"))


def _looks_placeholder_url(url: str) -> bool:
    lowered = url.lower()
    return any(marker in lowered for marker in PLACEHOLDER_URL_MARKERS)
