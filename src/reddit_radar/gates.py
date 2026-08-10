from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional

from .canonicalization import canonicalize_reddit_url, is_reddit_thread_url
from .models import CandidatePost, has_complete_provenance


DEFAULT_MINIMUM_REAL = 80
DEFAULT_MAXIMUM_REAL = 120
PLACEHOLDER_SUMMARY_MARKERS = (
    "reviewer summary needed",
    "placeholder",
    "sample candidate",
    "synthetic fixture",
    "self promotion",
)
PLACEHOLDER_URL_MARKERS = ("/example/", "/r/example/", "/comments/post_id/", "example.com")


class DataQualityGateError(ValueError):
    def __init__(self, errors: Iterable[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("\n".join(self.errors))


@dataclass(frozen=True)
class GateResult:
    candidate_count: int
    subreddit_count: int
    subreddit_counts: dict[str, int]


def validate_real_batch(
    candidates: Iterable[CandidatePost],
    *,
    minimum_count: int = DEFAULT_MINIMUM_REAL,
    maximum_count: int = DEFAULT_MAXIMUM_REAL,
    exclude_patterns: Iterable[str] = (),
    expected_batch_id: Optional[str] = None,
) -> GateResult:
    rows = list(candidates)
    errors: list[str] = []
    if minimum_count < 0 or maximum_count < minimum_count:
        errors.append("minimum_count and maximum_count must define a non-negative ordered range")
    accessible_rows = [
        (index, candidate)
        for index, candidate in enumerate(rows, start=1)
        if candidate.access_status == "accessible"
    ]
    if len(accessible_rows) < minimum_count:
        errors.append(
            f"real-data gate requires at least {minimum_count} accessible candidates; "
            f"found {len(accessible_rows)}"
        )
    if len(accessible_rows) > maximum_count:
        errors.append(
            f"real-data gate allows at most {maximum_count} accessible candidates; "
            f"found {len(accessible_rows)}"
        )

    subreddit_counts: dict[str, int] = {}
    urls: set[str] = set()
    patterns = tuple(sorted({str(item).strip().lower() for item in exclude_patterns if str(item).strip()}))
    for index, candidate in enumerate(rows, start=1):
        if candidate.access_status != "accessible":
            errors.append(
                f"row {index} access_status must be accessible, got {candidate.access_status!r}"
            )
            continue
        subreddit = candidate.subreddit.strip().lower()
        if subreddit:
            subreddit_counts[subreddit] = subreddit_counts.get(subreddit, 0) + 1
        else:
            errors.append(f"row {index} is missing subreddit")

        if candidate.url in urls:
            errors.append(f"row {index} duplicates canonical Reddit URL {candidate.url}")
        urls.add(candidate.url)
        try:
            canonical_url = canonicalize_reddit_url(candidate.url)
            if candidate.url != canonical_url:
                errors.append(f"row {index} URL is not canonical: {candidate.url}")
        except ValueError:
            canonical_url = ""
        if not is_reddit_thread_url(candidate.url):
            errors.append(f"row {index} must use a canonical Reddit thread URL")
        if any(marker in candidate.url.lower() for marker in PLACEHOLDER_URL_MARKERS):
            errors.append(f"row {index} appears to use a placeholder/sample URL")
        if candidate.review_status != "reviewed":
            errors.append(f"row {index} must be review_status=reviewed, got {candidate.review_status!r}")
        if not candidate.text.strip():
            errors.append(f"row {index} is missing a short reviewer summary")
        lowered_summary = f"{candidate.title}\n{candidate.text}".lower()
        if any(marker in lowered_summary for marker in PLACEHOLDER_SUMMARY_MARKERS):
            errors.append(f"row {index} has a placeholder/sample/promotion summary")
        if not has_complete_provenance(candidate):
            errors.append(f"row {index} is missing complete provenance")
        if not candidate.source or not candidate.channel or not candidate.batch_id:
            errors.append(f"row {index} is missing source/channel/batch provenance")
        if not (candidate.original_query or candidate.discovery_method):
            errors.append(f"row {index} needs original_query or discovery_method")
        if expected_batch_id is not None and candidate.batch_id != expected_batch_id:
            errors.append(
                f"row {index} batch_id {candidate.batch_id!r} does not match expected {expected_batch_id!r}"
            )
        if not candidate.collected_at or not _is_timezone_aware(candidate.collected_at):
            errors.append(f"row {index} collected_at must be timezone-aware ISO-8601")
        if candidate.created_at and not _is_timezone_aware(candidate.created_at):
            errors.append(f"row {index} created_at must be timezone-aware ISO-8601")
        if any(pattern in f"{candidate.title}\n{candidate.text}".lower() for pattern in patterns):
            errors.append(f"row {index} matches an excluded pattern")

    if len(subreddit_counts) < 3:
        errors.append(f"real-data gate requires at least 3 subreddits; found {len(subreddit_counts)}")
    if accessible_rows and max(subreddit_counts.values(), default=0) / len(accessible_rows) > 0.60:
        dominant, count = max(subreddit_counts.items(), key=lambda item: (item[1], item[0]))
        errors.append(
            f"subreddit {dominant} has {count}/{len(accessible_rows)} accessible candidates, "
            "exceeding the 60% limit"
        )

    if errors:
        raise DataQualityGateError(errors)
    return GateResult(
        candidate_count=len(accessible_rows),
        subreddit_count=len(subreddit_counts),
        subreddit_counts=dict(sorted(subreddit_counts.items())),
    )


def _is_timezone_aware(value: str) -> bool:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None
