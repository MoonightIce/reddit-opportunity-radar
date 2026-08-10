from __future__ import annotations

import json
import os
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .canonicalization import canonicalize_reddit_url
from .models import CandidatePost
from .storage import write_json


API_BASE = "https://oauth.reddit.com"
DEFAULT_USER_AGENT = "reddit-opportunity-radar/0.1 by local-research-workflow"


class RedditApiConfigError(ValueError):
    pass


def require_bearer_token(environ: dict[str, str] | None = None) -> str:
    env = environ if environ is not None else os.environ
    token = env.get("REDDIT_BEARER_TOKEN", "").strip()
    if not token:
        raise RedditApiConfigError("Set REDDIT_BEARER_TOKEN before using Reddit API collection.")
    return token


def build_search_url(subreddit: str, query: str, limit: int = 10, sort: str = "relevance", timeframe: str = "year") -> str:
    safe_limit = max(1, min(limit, 25))
    params = urlencode(
        {
            "q": query,
            "restrict_sr": "1",
            "sort": sort,
            "t": timeframe,
            "limit": str(safe_limit),
        }
    )
    return f"{API_BASE}/r/{subreddit}/search?{params}"


def fetch_listing(url: str, bearer_token: str, user_agent: str = DEFAULT_USER_AGENT, timeout: int = 20) -> dict[str, Any]:
    request = Request(
        url,
        headers={
            "Authorization": f"Bearer {bearer_token}",
            "User-Agent": user_agent,
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def posts_from_listing(listing: dict[str, Any], source: str) -> list[CandidatePost]:
    posts: list[CandidatePost] = []
    for child in listing.get("data", {}).get("children", []):
        data = child.get("data", {})
        title = str(data.get("title", "")).strip()
        permalink = str(data.get("permalink", "")).strip()
        subreddit = str(data.get("subreddit", "")).strip()
        if not title or not permalink or not subreddit:
            continue
        posts.append(
            CandidatePost(
                title=title,
                url=canonicalize_reddit_url(_absolute_reddit_url(permalink)),
                subreddit=subreddit,
                source=source,
                channel="reddit-oauth-search",
                review_status="pending",
                access_status="unknown",
                text="",
                score=_int_or_zero(data.get("score")),
                comments=_int_or_zero(data.get("num_comments")),
                created_at=_created_at_iso(data.get("created_utc")),
            )
        )
    return posts


def collect_search_candidates(
    subreddit: str,
    query: str,
    bearer_token: str,
    limit: int = 10,
    sort: str = "relevance",
    timeframe: str = "year",
) -> list[CandidatePost]:
    url = build_search_url(subreddit, query, limit=limit, sort=sort, timeframe=timeframe)
    listing = fetch_listing(url, bearer_token)
    return posts_from_listing(listing, source=f"reddit-api:search:{subreddit}")


def write_candidates(posts: list[CandidatePost], output_path: Path) -> None:
    write_json(output_path, [asdict(post) for post in posts])


def _absolute_reddit_url(permalink: str) -> str:
    if permalink.startswith("http://") or permalink.startswith("https://"):
        return permalink
    return f"https://www.reddit.com{permalink}"


def _int_or_zero(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _created_at_iso(value: Any) -> Optional[str]:
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return None
