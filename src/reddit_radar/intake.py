from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Optional, Protocol

from .canonicalization import canonicalize_reddit_url
from .candidate_identity import candidate_id_for_url
from .models import (
    ACCESS_STATUSES,
    CandidatePost,
    REVIEW_STATUSES,
    has_complete_provenance,
    utc_now_iso,
)
from .reddit_api import collect_search_candidates, require_bearer_token
from .storage import load_json


class AdapterError(ValueError):
    """Raised when an input adapter cannot produce a safe candidate batch."""


@dataclass(frozen=True)
class AdapterContext:
    input_path: Path
    batch_id: str
    limit: int
    subreddit: Optional[str] = None
    query: Optional[str] = None


class CandidateAdapter(Protocol):
    def load(self, context: AdapterContext) -> list[dict[str, Any]]:
        ...


class ManualBatchAdapter:
    """Read a CSV or JSON batch without writing or contacting external services."""

    def load(self, context: AdapterContext) -> list[dict[str, Any]]:
        path = context.input_path
        if not path.exists():
            raise AdapterError(f"input file does not exist: {path}")
        if path.suffix.lower() == ".json":
            try:
                value = load_json(path)
            except (OSError, ValueError) as exc:
                raise AdapterError("could not read manual JSON input") from exc
            if isinstance(value, list):
                rows = value
            elif isinstance(value, dict) and isinstance(value.get("candidates"), list):
                rows = value["candidates"]
            else:
                raise AdapterError("JSON input must contain a candidate list")
            if not all(isinstance(row, dict) for row in rows):
                raise AdapterError("JSON input candidate rows must be objects")
            return rows
        if path.suffix.lower() == ".csv":
            try:
                with path.open("r", encoding="utf-8", newline="") as handle:
                    return [dict(row) for row in csv.DictReader(handle)]
            except OSError as exc:
                raise AdapterError("could not read manual CSV input") from exc
        raise AdapterError("manual input must be a .csv or .json file")


class RedditOAuthSearchAdapter:
    """Use the existing approved bearer-token search path and emit pending records."""

    def load(self, context: AdapterContext) -> list[dict[str, Any]]:
        subreddit, query = self._search_parameters(context)
        try:
            token = require_bearer_token()
            posts = collect_search_candidates(
                subreddit,
                query,
                token,
                limit=context.limit,
            )
        except Exception as exc:
            raise AdapterError(f"Reddit OAuth search failed closed: {type(exc).__name__}") from exc

        collected_at = utc_now_iso()
        return [
            asdict(
                replace(
                    post,
                    source="reddit-oauth-search",
                    channel="reddit-oauth-search",
                    original_query=query,
                    discovery_method="reddit-oauth-search",
                    batch_id=context.batch_id,
                    collected_at=collected_at,
                    review_status="pending",
                    access_status="unknown",
                    text="",
                    provenance_complete=False,
                )
            )
            for post in posts
        ]

    @staticmethod
    def _search_parameters(context: AdapterContext) -> tuple[str, str]:
        subreddit = (context.subreddit or "").strip()
        query = (context.query or "").strip()
        if subreddit and query:
            return subreddit, query
        if context.input_path.exists() and context.input_path.suffix.lower() == ".json":
            value = load_json(context.input_path)
            if isinstance(value, dict):
                subreddit = str(value.get("subreddit") or subreddit).strip()
                query = str(value.get("query") or query).strip()
        if not subreddit or not query:
            raise AdapterError("Reddit OAuth search requires subreddit and query")
        return subreddit, query


@dataclass(frozen=True)
class NormalizationResult:
    candidates: tuple[CandidatePost, ...]
    input_count: int
    invalid_count: int
    errors: tuple[str, ...]


ImportResult = NormalizationResult


def normalize_rows(
    rows: Iterable[dict[str, Any]],
    *,
    batch_id: str,
    default_channel: str = "manual-import",
    default_source: str = "manual-import",
) -> NormalizationResult:
    candidates: list[CandidatePost] = []
    errors: list[str] = []
    row_list = list(rows)
    for index, row in enumerate(row_list, start=1):
        try:
            candidates.append(
                normalize_row(
                    row,
                    batch_id=batch_id,
                    default_channel=default_channel,
                    default_source=default_source,
                )
            )
        except (TypeError, ValueError) as exc:
            errors.append(f"row {index}: {exc}")
    return NormalizationResult(
        candidates=tuple(candidates),
        input_count=len(row_list),
        invalid_count=len(errors),
        errors=tuple(errors),
    )


def normalize_row(
    row: dict[str, Any],
    *,
    batch_id: str,
    default_channel: str = "manual-import",
    default_source: str = "manual-import",
) -> CandidatePost:
    if not isinstance(row, dict):
        raise ValueError("candidate row must be an object")
    title = str(row.get("title") or "").strip()
    raw_url = str(row.get("url") or row.get("canonical_url") or "").strip()
    subreddit = str(row.get("subreddit") or "").strip().removeprefix("r/")
    if not title:
        raise ValueError("missing title")
    if not raw_url:
        raise ValueError("missing url")
    if not subreddit:
        raise ValueError("missing subreddit")

    text = str(row.get("text") or "").strip()
    if len(text) > 500:
        raise ValueError("text must be a short summary of at most 500 characters")

    canonical_url = canonicalize_reddit_url(raw_url)
    review_status = str(row.get("review_status") or "pending").strip().lower()
    if review_status not in REVIEW_STATUSES:
        raise ValueError(f"unknown review_status: {review_status}")
    access_status = str(row.get("access_status") or "unknown").strip().lower()
    if access_status not in ACCESS_STATUSES:
        raise ValueError(f"unknown access_status: {access_status}")

    source_value = str(row.get("source") or default_source).strip()
    channel_value = str(row.get("channel") or default_channel).strip()
    query_value = str(row.get("original_query") or "").strip()
    discovery_value = str(row.get("discovery_method") or "").strip()
    supplied_batch_id = str(row.get("batch_id") or "").strip()
    if supplied_batch_id and supplied_batch_id != batch_id:
        raise ValueError(
            f"batch_id mismatch: row has {supplied_batch_id!r}, expected {batch_id!r}"
        )
    batch_value = batch_id
    collected_value = str(row.get("collected_at") or utc_now_iso()).strip()

    candidate = CandidatePost.from_mapping(
        {
            "title": title,
            "url": canonical_url,
            "subreddit": subreddit,
            "source": source_value,
            "text": text,
            "channel": channel_value,
            "original_query": query_value,
            "discovery_method": discovery_value,
            "batch_id": batch_value,
            "review_status": review_status,
            "access_status": access_status,
            "score": row.get("score"),
            "comments": row.get("comments"),
            "created_at": row.get("created_at"),
            "collected_at": collected_value,
            "provenance_complete": False,
        }
    )
    computed_provenance = _has_explicit_provenance(row) and has_complete_provenance(candidate)
    return CandidatePost(
        **{
            **candidate.as_dict(),
            "candidate_id": candidate_id_for_url(canonical_url),
            "provenance_complete": computed_provenance,
        }
    )


def _has_explicit_provenance(row: dict[str, Any]) -> bool:
    return bool(
        str(row.get("source") or "").strip()
        and str(row.get("channel") or "").strip()
        and str(row.get("batch_id") or "").strip()
        and str(row.get("collected_at") or "").strip()
        and (str(row.get("original_query") or "").strip() or str(row.get("discovery_method") or "").strip())
        and str(row.get("review_status") or "").strip()
    )


@dataclass(frozen=True)
class FilterResult:
    candidates: tuple[CandidatePost, ...]
    duplicate_count: int
    excluded_count: int
    rejection_summary: tuple[dict[str, Any], ...]


def dedupe_and_exclude(
    candidates: Iterable[CandidatePost],
    *,
    exclude_patterns: Iterable[str] = (),
    existing_urls: Iterable[str] = (),
) -> FilterResult:
    patterns = tuple(sorted({str(pattern).strip().lower() for pattern in exclude_patterns if str(pattern).strip()}))
    seen = set()
    for url in existing_urls:
        try:
            seen.add(canonicalize_reddit_url(url))
        except ValueError:
            continue

    accepted: list[CandidatePost] = []
    duplicates = 0
    excluded = 0
    reasons: dict[str, int] = {}
    for candidate in candidates:
        if candidate.url in seen:
            duplicates += 1
            reasons["duplicate_url"] = reasons.get("duplicate_url", 0) + 1
            continue
        haystack = f"{candidate.title}\n{candidate.text}".lower()
        matched = next((pattern for pattern in patterns if pattern in haystack), None)
        if matched:
            excluded += 1
            reason = f"exclude_pattern:{matched}"
            reasons[reason] = reasons.get(reason, 0) + 1
            continue
        seen.add(candidate.url)
        accepted.append(candidate)

    summary = tuple(
        {"reason": reason, "count": count}
        for reason, count in sorted(reasons.items())
    )
    return FilterResult(
        candidates=tuple(accepted),
        duplicate_count=duplicates,
        excluded_count=excluded,
        rejection_summary=summary,
    )


def load_existing_urls(paths: Iterable[Path]) -> set[str]:
    urls: set[str] = set()
    for path in paths:
        adapter = ManualBatchAdapter()
        rows = adapter.load(AdapterContext(path, "existing", 0))
        for row in rows:
            raw_url = row.get("url") or row.get("canonical_url")
            if raw_url:
                try:
                    urls.add(canonicalize_reddit_url(str(raw_url)))
                except ValueError:
                    continue
    return urls
