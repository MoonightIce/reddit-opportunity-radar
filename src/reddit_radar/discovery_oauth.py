from __future__ import annotations

import re
from typing import Any, Mapping

from .discovery_plan import (
    OAUTH_MAX_LIMIT,
    OAUTH_SORTS,
    OAUTH_TIMEFRAMES,
    REDDIT_SUBREDDIT_PATTERN,
)
from .models import CandidatePost
from .reddit_api import collect_search_candidates


_SITE_SUBREDDIT_PREFIX = re.compile(
    r"^\s*site\s*:\s*reddit\.com/r/(?P<subreddit>[A-Za-z0-9_+-]+)\s*",
    re.IGNORECASE,
)


def validate_oauth_query_spec(query_spec: Mapping[str, Any]) -> None:
    """Enforce the complete typed request contract before calling Reddit."""
    if not isinstance(query_spec, Mapping):
        raise ValueError("OAuth QuerySpec must be an object")
    if query_spec.get("channel") != "reddit-oauth-search":
        raise ValueError("OAuth QuerySpec channel is invalid")
    query = query_spec.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("OAuth QuerySpec query must be a non-empty string")
    subreddit = query_spec.get("subreddit")
    if not isinstance(subreddit, str) or not REDDIT_SUBREDDIT_PATTERN.fullmatch(subreddit.strip()):
        raise ValueError("OAuth QuerySpec subreddit is invalid")
    sort = query_spec.get("sort")
    if not isinstance(sort, str) or sort not in OAUTH_SORTS:
        raise ValueError("OAuth QuerySpec sort is invalid")
    timeframe = query_spec.get("timeframe")
    if not isinstance(timeframe, str) or timeframe not in OAUTH_TIMEFRAMES:
        raise ValueError("OAuth QuerySpec timeframe is invalid")
    limit = query_spec.get("limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= OAUTH_MAX_LIMIT:
        raise ValueError(
            f"OAuth QuerySpec limit must be an integer between 1 and {OAUTH_MAX_LIMIT}"
        )
    authorization = query_spec.get("authorization")
    if authorization is not None and authorization != "reddit_bearer_token":
        raise ValueError("OAuth QuerySpec authorization is invalid")


def adapter_query_for(query: str, subreddit: str) -> str:
    """Remove only the leading Reddit site restriction before API search."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("OAuth query must be a non-empty string")
    if not isinstance(subreddit, str) or not subreddit.strip():
        raise ValueError("OAuth subreddit must be a non-empty string")
    match = _SITE_SUBREDDIT_PREFIX.match(query)
    if match and match.group("subreddit").casefold() != subreddit.strip().removeprefix("r/").casefold():
        raise ValueError("OAuth site restriction does not match the QuerySpec subreddit")
    adapter_query = query[match.end() :].strip() if match else query.strip()
    if not adapter_query:
        raise ValueError("OAuth query has no terms after the site restriction")
    return adapter_query


class RedditOAuthDiscoveryAdapter:
    """Narrow adapter seam for the already-approved Reddit API search path."""

    def discover(
        self,
        query_spec: Mapping[str, Any],
        bearer_token: str,
    ) -> list[dict[str, Any]]:
        if not isinstance(bearer_token, str) or not bearer_token.strip():
            raise ValueError("OAuth bearer token is required")
        validate_oauth_query_spec(query_spec)
        query = query_spec["query"]
        subreddit = query_spec["subreddit"]
        adapter_query = adapter_query_for(query, subreddit)
        posts = collect_search_candidates(
            subreddit,
            adapter_query,
            bearer_token,
            limit=query_spec["limit"],
            sort=query_spec["sort"],
            timeframe=query_spec["timeframe"],
        )
        return [post.as_dict() if isinstance(post, CandidatePost) else dict(post) for post in posts]
