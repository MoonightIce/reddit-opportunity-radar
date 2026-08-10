from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit


_REDDIT_HOST = "www.reddit.com"
_THREAD_PATH = re.compile(r"^/r/[^/]+/comments/[^/]+(?:/.*)?$", re.IGNORECASE)


def canonicalize_reddit_url(url: str) -> str:
    raw = str(url or "").strip()
    try:
        parsed = urlsplit(raw)
        hostname = (parsed.hostname or "").lower().rstrip(".")
    except ValueError as exc:
        raise ValueError(f"invalid Reddit URL: {raw!r}") from exc

    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("Reddit URL must use http or https")
    if not _is_reddit_host(hostname):
        raise ValueError("URL host must be reddit.com or a reddit.com subdomain")
    if parsed.username or parsed.password or parsed.port is not None:
        raise ValueError("Reddit URL must not contain credentials or a custom port")

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if not path.startswith("/"):
        path = f"/{path}"
    path = path.rstrip("/") or "/"
    return urlunsplit(("https", _REDDIT_HOST, path, "", ""))


def is_reddit_thread_url(url: str) -> bool:
    try:
        canonical = canonicalize_reddit_url(url)
    except ValueError:
        return False
    return bool(_THREAD_PATH.match(urlsplit(canonical).path))


def _is_reddit_host(hostname: str) -> bool:
    return hostname == "reddit.com" or hostname.endswith(".reddit.com")
