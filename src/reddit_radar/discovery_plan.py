from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from .canonicalization import canonicalize_reddit_url


SCHEMA_VERSION = "reddit-opportunity-radar.discovery-plan/v1"
MANIFEST_SCHEMA_VERSION = "reddit-opportunity-radar.discovery-manifest/v1"
SEED_SCHEMA_VERSION = "reddit-opportunity-radar.discovery-seed/v1"
SUPPORTED_CHANNELS = (
    "manual-import",
    "reddit-oauth-search",
    "public-web-search-receipt",
)
DEFAULT_CHANNELS = SUPPORTED_CHANNELS
_BATCH_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
REDDIT_SUBREDDIT_PATTERN = re.compile(r"^[A-Za-z0-9_+-]{1,40}$")
_TARGETED_SUBREDDIT = re.compile(r"site:\s*reddit\.com/r/([A-Za-z0-9_+-]+)", re.IGNORECASE)
_SUBREDDIT_PATH = re.compile(r"^/r/([^/]+)", re.IGNORECASE)
OAUTH_SORTS = frozenset({"relevance", "hot", "top", "new", "comments"})
OAUTH_TIMEFRAMES = frozenset({"hour", "day", "week", "month", "year", "all"})
OAUTH_MAX_LIMIT = 25
SEED_PUBLIC_CHANNEL = "public-web-search"
SEED_CHANNELS = frozenset({SEED_PUBLIC_CHANNEL, "manual-import"})


class DiscoveryPlanError(ValueError):
    """Raised when a discovery plan cannot be compiled or published safely."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _digest(value: Any) -> str:
    return f"sha256:{hashlib.sha256(_canonical_json(value)).hexdigest()}"


def _bytes_digest(value: bytes) -> str:
    return f"sha256:{hashlib.sha256(value).hexdigest()}"


def _pretty_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _rename_directory_noreplace(staging: Path, target: Path) -> None:
    """Rename a staged directory with an OS-level no-replace guarantee.

    ``Path.exists()`` followed by ``os.replace`` is a TOCTOU overwrite: a
    competing publisher can create the target after the preflight check and
    still be silently replaced.  macOS exposes ``renameatx_np`` with
    ``RENAME_EXCL`` and Linux exposes the equivalent ``renameat2`` with
    ``RENAME_NOREPLACE``.  Unsupported platforms fail closed instead of
    falling back to an unsafe rename sequence.
    """
    if sys.platform == "darwin":
        function_name = "renameatx_np"
        flags = 0x00000004  # RENAME_EXCL
        at_fdcwd = -2  # macOS AT_FDCWD
    elif sys.platform.startswith("linux"):
        function_name = "renameat2"
        flags = 0x00000001  # RENAME_NOREPLACE
        at_fdcwd = -100  # Linux AT_FDCWD
    else:
        raise DiscoveryPlanError(
            "atomic no-overwrite directory publication is unsupported on this platform"
        )

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        function = getattr(libc, function_name)
    except (AttributeError, OSError) as exc:
        raise DiscoveryPlanError(
            "atomic no-overwrite directory publication is unavailable"
        ) from exc

    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    function.restype = ctypes.c_int
    result = function(
        at_fdcwd,
        os.fsencode(staging),
        at_fdcwd,
        os.fsencode(target),
        flags,
    )
    if result == 0:
        return
    error_number = ctypes.get_errno()
    if error_number == errno.EEXIST:
        raise FileExistsError(error_number, os.strerror(error_number), os.fspath(target))
    raise OSError(error_number, os.strerror(error_number), os.fspath(target))


def _publish_staging_directory(staging: Path, target: Path) -> None:
    """Publish one fully verified directory without replacing a competitor."""
    try:
        _rename_directory_noreplace(staging, target)
    except FileExistsError as exc:
        raise DiscoveryPlanError(
            "output directory appeared during atomic publish; refusing to overwrite"
        ) from exc


def _record(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DiscoveryPlanError(f"{label} must be an object")
    return value


def _non_empty_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DiscoveryPlanError(f"{label} must be a non-empty string")
    return value.strip()


def _optional_string(item: Mapping[str, Any], field: str, label: str, default: str = "") -> str:
    value = item.get(field)
    if value is None or value == "":
        return default
    if not isinstance(value, str):
        raise DiscoveryPlanError(f"{label}.{field} must be a string")
    return value.strip()


def _validate_batch_id(batch_id: str) -> str:
    if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
        raise DiscoveryPlanError("batch_id must match [a-z0-9][a-z0-9._-]{0,63}")
    return batch_id


def _validate_locale(value: str, label: str) -> str:
    value = _non_empty_string(value, label)
    if len(value) > 32 or not re.fullmatch(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*", value):
        raise DiscoveryPlanError(f"{label} is invalid")
    return value


def _parse_channels_config(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return DEFAULT_CHANNELS

    configured: list[str] = []
    if isinstance(raw, dict):
        items = list(raw.items())
        for name, setting in items:
            channel = _validate_channel_name(name)
            enabled = True
            if isinstance(setting, bool):
                enabled = setting
            elif isinstance(setting, dict):
                unknown = set(setting) - {"enabled"}
                if unknown:
                    raise DiscoveryPlanError(
                        f"channels.{channel} contains unknown fields: {sorted(unknown)}"
                    )
                if "enabled" in setting and not isinstance(setting["enabled"], bool):
                    raise DiscoveryPlanError(f"channels.{channel}.enabled must be boolean")
                enabled = setting.get("enabled", True)
            else:
                raise DiscoveryPlanError(f"channels.{channel} must be boolean or object")
            if enabled:
                configured.append(channel)
    elif isinstance(raw, list):
        for index, value in enumerate(raw, start=1):
            if isinstance(value, str):
                channel = _validate_channel_name(value)
                enabled = True
            elif isinstance(value, dict):
                unknown = set(value) - {"name", "id", "enabled"}
                if unknown:
                    raise DiscoveryPlanError(
                        f"channels[{index}] contains unknown fields: {sorted(unknown)}"
                    )
                channel = _validate_channel_name(value.get("name", value.get("id")))
                enabled = value.get("enabled", True)
                if not isinstance(enabled, bool):
                    raise DiscoveryPlanError(f"channels[{index}].enabled must be boolean")
            else:
                raise DiscoveryPlanError(f"channels[{index}] must be a string or object")
            if enabled:
                configured.append(channel)
    else:
        raise DiscoveryPlanError("channels must be a list or object")

    if len(set(configured)) != len(configured):
        raise DiscoveryPlanError("channels contains duplicate entries")
    return _ordered_channels(configured)


def _validate_channel_name(value: Any) -> str:
    channel = _non_empty_string(value, "channel")
    if channel not in SUPPORTED_CHANNELS:
        raise DiscoveryPlanError(f"unknown channel: {channel}")
    return channel


def _ordered_channels(channels: Iterable[str]) -> tuple[str, ...]:
    requested = tuple(channels)
    if len(set(requested)) != len(requested):
        raise DiscoveryPlanError("channels contains duplicate entries")
    for channel in requested:
        _validate_channel_name(channel)
    order = {channel: index for index, channel in enumerate(SUPPORTED_CHANNELS)}
    return tuple(sorted(requested, key=order.__getitem__))


def _requested_channels(raw: Any, configured: tuple[str, ...]) -> tuple[str, ...]:
    if raw is None:
        return configured
    if isinstance(raw, str):
        values = [item.strip() for item in raw.split(",") if item.strip()]
    elif isinstance(raw, (list, tuple, set)):
        values = []
        for item in raw:
            if not isinstance(item, str):
                raise DiscoveryPlanError("channels must contain strings")
            values.extend(part.strip() for part in item.split(",") if part.strip())
    else:
        raise DiscoveryPlanError("channels must be a comma-separated string or list")
    requested = _ordered_channels(values)
    disabled = [channel for channel in requested if channel not in configured]
    if disabled:
        raise DiscoveryPlanError(f"channel is disabled by sources configuration: {disabled[0]}")
    return requested


def _load_subreddits(sources: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = sources.get("subreddits", [])
    if not isinstance(raw, list):
        raise DiscoveryPlanError("subreddits must be a list")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, value in enumerate(raw, start=1):
        item = _record(value, f"subreddits[{index}]")
        unknown = set(item) - {"name", "priority", "persona", "themes", "why"}
        if unknown:
            raise DiscoveryPlanError(
                f"subreddits[{index}] contains unknown fields: {sorted(unknown)}"
            )
        name = _non_empty_string(item.get("name"), f"subreddits[{index}].name").removeprefix("r/")
        if not REDDIT_SUBREDDIT_PATTERN.fullmatch(name):
            raise DiscoveryPlanError(f"subreddits[{index}].name is invalid")
        key = name.casefold()
        if key in seen:
            raise DiscoveryPlanError(f"duplicate subreddit: {name}")
        seen.add(key)
        for field in ("priority", "persona", "why"):
            if field in item and not isinstance(item[field], str):
                raise DiscoveryPlanError(f"subreddits[{index}].{field} must be a string")
        for field in ("themes",):
            if field in item and (
                not isinstance(item[field], list)
                or not all(isinstance(theme, str) and theme.strip() for theme in item[field])
            ):
                raise DiscoveryPlanError(f"subreddits[{index}].{field} must be a list of strings")
        result.append({"name": name, **{field: item[field] for field in ("priority", "persona", "themes", "why") if field in item}})
    return result


def _load_queries(sources: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = sources.get("queries", [])
    if not isinstance(raw, list):
        raise DiscoveryPlanError("queries must be a list")
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for index, value in enumerate(raw, start=1):
        if isinstance(value, str):
            query = _non_empty_string(value, f"queries[{index}]")
            item: dict[str, Any] = {"query": query}
        else:
            item = _record(value, f"queries[{index}]")
            query = _non_empty_string(item.get("query"), f"queries[{index}].query")
            unknown = set(item) - {"query", "subreddit", "sort", "timeframe", "limit"}
            if unknown:
                raise DiscoveryPlanError(
                    f"queries[{index}] contains unknown fields: {sorted(unknown)}"
                )
            item = dict(item)
            item["query"] = query
        raw_subreddit = item.get("subreddit", "")
        if raw_subreddit not in (None, "") and not isinstance(raw_subreddit, str):
            raise DiscoveryPlanError(f"queries[{index}].subreddit must be a string")
        explicit_subreddit = str(raw_subreddit or "").strip().removeprefix("r/")
        if explicit_subreddit and not REDDIT_SUBREDDIT_PATTERN.fullmatch(explicit_subreddit):
            raise DiscoveryPlanError(f"queries[{index}].subreddit is invalid")
        if "limit" in item and (
            not isinstance(item["limit"], int) or isinstance(item["limit"], bool) or not 1 <= item["limit"] <= 100
        ):
            raise DiscoveryPlanError(f"queries[{index}].limit must be an integer between 1 and 100")
        for field in ("sort", "timeframe"):
            if field in item:
                if not isinstance(item[field], str) or not item[field].strip():
                    raise DiscoveryPlanError(
                        f"queries[{index}].{field} must be a non-empty string"
                    )
                item[field] = item[field].strip()
        target = _targeted_subreddit(query)
        effective_target = explicit_subreddit or target or ""
        key = (query.casefold(), effective_target.casefold())
        if key in seen:
            raise DiscoveryPlanError(f"duplicate query: {query}")
        seen.add(key)
        result.append({"query": query, **{field: item[field] for field in ("subreddit", "sort", "timeframe", "limit") if field in item}})
    return result


def _load_manual_links(sources: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = sources.get("manual_links", [])
    if not isinstance(raw, list):
        raise DiscoveryPlanError("manual_links must be a list")
    result: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for index, value in enumerate(raw, start=1):
        if isinstance(value, str):
            item: dict[str, Any] = {"url": value}
        else:
            item = _record(value, f"manual_links[{index}]")
            unknown = set(item) - {
                "url", "subreddit", "title", "original_query", "discovery_method", "source", "channel"
            }
            if unknown:
                raise DiscoveryPlanError(
                    f"manual_links[{index}] contains unknown fields: {sorted(unknown)}"
                )
        raw_url = _non_empty_string(item.get("url"), f"manual_links[{index}].url")
        try:
            url = canonicalize_reddit_url(raw_url)
        except ValueError as exc:
            raise DiscoveryPlanError(f"manual_links[{index}].url is not a valid Reddit URL") from exc
        if url in seen_urls:
            raise DiscoveryPlanError(f"duplicate manual link: {url}")
        seen_urls.add(url)
        parsed_subreddit = _subreddit_from_url(url)
        raw_subreddit = item.get("subreddit", "")
        if raw_subreddit not in (None, "") and not isinstance(raw_subreddit, str):
            raise DiscoveryPlanError(f"manual_links[{index}].subreddit must be a string")
        explicit_subreddit = str(raw_subreddit or "").strip().removeprefix("r/")
        if explicit_subreddit and explicit_subreddit.casefold() != parsed_subreddit.casefold():
            raise DiscoveryPlanError(f"manual_links[{index}].subreddit conflicts with URL")
        if "channel" in item and item["channel"] != "manual-import":
            _validate_channel_name(item["channel"])
            raise DiscoveryPlanError("manual_links must use the manual-import channel")
        result.append(
            {
                "entry_type": "manual-link",
                "query_id": "",
                "url": url,
                "subreddit": explicit_subreddit or parsed_subreddit,
                "title": _optional_string(item, "title", f"manual_links[{index}]"),
                "original_query": _optional_string(
                    item, "original_query", f"manual_links[{index}]"
                ),
                "discovery_method": _optional_string(
                    item, "discovery_method", f"manual_links[{index}]", "manual-link"
                ),
                "source": _optional_string(
                    item, "source", f"manual_links[{index}]", "manual-link"
                ),
                "channel": "manual-import",
            }
        )
    return result


def _validate_oauth_query_values(item: Mapping[str, Any], label: str) -> None:
    """Validate the closed typed contract consumed by the OAuth adapter."""
    sort = item.get("sort", "relevance")
    if not isinstance(sort, str) or sort not in OAUTH_SORTS:
        raise DiscoveryPlanError(
            f"{label}.sort must be one of: {', '.join(sorted(OAUTH_SORTS))}"
        )
    timeframe = item.get("timeframe", "year")
    if not isinstance(timeframe, str) or timeframe not in OAUTH_TIMEFRAMES:
        raise DiscoveryPlanError(
            f"{label}.timeframe must be one of: {', '.join(sorted(OAUTH_TIMEFRAMES))}"
        )
    limit = item.get("limit", 10)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= OAUTH_MAX_LIMIT:
        raise DiscoveryPlanError(
            f"{label}.limit must be an integer between 1 and {OAUTH_MAX_LIMIT} for OAuth"
        )


def _targeted_subreddit(query: str) -> str | None:
    match = _TARGETED_SUBREDDIT.search(query)
    return match.group(1) if match else None


def _subreddit_from_url(url: str) -> str:
    match = _SUBREDDIT_PATH.match(urlsplit(url).path)
    if not match:
        raise DiscoveryPlanError("manual link must point to a subreddit path")
    return match.group(1)


def _query_id(entry: Mapping[str, Any]) -> str:
    stable_fields = {key: entry[key] for key in sorted(entry) if key not in {"query_id"}}
    return f"q_{_digest(stable_fields).removeprefix('sha256:')}"


def _validate_sources(
    sources: Mapping[str, Any],
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    tuple[str, ...],
    list[str],
]:
    allowed = {"subreddits", "queries", "theme_keywords", "exclude_patterns", "manual_links", "channels"}
    unknown = set(sources) - allowed
    if unknown:
        raise DiscoveryPlanError(f"sources contains unknown fields: {sorted(unknown)}")
    for field in ("theme_keywords", "exclude_patterns"):
        if field in sources and (
            not isinstance(sources[field], list)
            or not all(isinstance(item, str) and item.strip() for item in sources[field])
        ):
            raise DiscoveryPlanError(f"{field} must be a list of non-empty strings")
    subreddits = _load_subreddits(sources)
    queries = _load_queries(sources)
    manual_links = _load_manual_links(sources)
    configured_channels = _parse_channels_config(sources.get("channels"))
    exclude_patterns = [
        item.strip() for item in sources.get("exclude_patterns", [])
    ]
    return subreddits, queries, manual_links, configured_channels, exclude_patterns


def _validate_seed_plan(seed: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate the small, typed batch-local input used to compile a plan.

    This is deliberately not a second discovery plan format.  It is a closed
    seed vocabulary which is converted into the existing sources contract, so
    downstream stages continue to validate one plan shape only.
    """
    expected_keys = {
        "schema_version",
        "topic",
        "country",
        "locale",
        "channels",
        "exclude_patterns",
        "queries",
    }
    if not isinstance(seed, Mapping):
        raise DiscoveryPlanError("seed plan must be an object")
    unknown = set(seed) - expected_keys
    missing = expected_keys - set(seed)
    if unknown or missing:
        raise DiscoveryPlanError(
            f"seed plan fields are invalid; unknown={sorted(unknown)}, missing={sorted(missing)}"
        )
    if seed.get("schema_version") != SEED_SCHEMA_VERSION:
        raise DiscoveryPlanError("seed plan schema_version is unsupported")
    topic = _non_empty_string(seed.get("topic"), "seed.topic")
    raw_country = seed.get("country")
    if not isinstance(raw_country, str):
        raise DiscoveryPlanError("seed.country must be a string")
    country = _validate_locale(raw_country.upper(), "seed.country")
    locale = _validate_locale(seed.get("locale"), "seed.locale")

    raw_channels = seed.get("channels")
    if (
        not isinstance(raw_channels, list)
        or not raw_channels
        or not all(isinstance(channel, str) and channel.strip() for channel in raw_channels)
        or len(set(raw_channels)) != len(raw_channels)
        or any(channel not in SEED_CHANNELS for channel in raw_channels)
        or SEED_PUBLIC_CHANNEL not in raw_channels
    ):
        raise DiscoveryPlanError(
            "seed.channels must contain public-web-search and only supported seed channels"
        )

    exclude_patterns = seed.get("exclude_patterns")
    if (
        not isinstance(exclude_patterns, list)
        or not all(isinstance(item, str) and item.strip() for item in exclude_patterns)
    ):
        raise DiscoveryPlanError("seed.exclude_patterns must be a list of non-empty strings")

    raw_queries = seed.get("queries")
    if not isinstance(raw_queries, list) or len(raw_queries) < 3:
        raise DiscoveryPlanError("seed.queries must contain at least three queries")
    query_keys = {
        "query",
        "subreddit",
        "channel",
        "country",
        "locale",
        "sort",
        "timeframe",
        "limit",
        "authorization",
    }
    seen: set[tuple[str, str]] = set()
    queries: list[dict[str, Any]] = []
    subreddits: list[str] = []
    for index, raw in enumerate(raw_queries, start=1):
        item = _record(raw, f"seed.queries[{index}]")
        unknown = set(item) - query_keys
        if unknown or set(item) != query_keys:
            raise DiscoveryPlanError(
                f"seed.queries[{index}] must contain exactly the typed query fields"
            )
        query = _non_empty_string(item.get("query"), f"seed.queries[{index}].query")
        subreddit = _non_empty_string(item.get("subreddit"), f"seed.queries[{index}].subreddit")
        subreddit = subreddit.removeprefix("r/")
        if not REDDIT_SUBREDDIT_PATTERN.fullmatch(subreddit):
            raise DiscoveryPlanError(f"seed.queries[{index}].subreddit is invalid")
        if item.get("channel") != SEED_PUBLIC_CHANNEL:
            raise DiscoveryPlanError(
                f"seed.queries[{index}].channel must be public-web-search"
            )
        if item.get("country") != country or item.get("locale") != locale:
            raise DiscoveryPlanError(f"seed.queries[{index}] locale does not match seed")
        sort = item.get("sort")
        timeframe = item.get("timeframe")
        if not isinstance(sort, str) or sort not in OAUTH_SORTS:
            raise DiscoveryPlanError(f"seed.queries[{index}].sort is invalid")
        if not isinstance(timeframe, str) or timeframe not in OAUTH_TIMEFRAMES:
            raise DiscoveryPlanError(f"seed.queries[{index}].timeframe is invalid")
        limit = item.get("limit")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise DiscoveryPlanError(f"seed.queries[{index}].limit must be an integer between 1 and 100")
        if item.get("authorization") != "public_no_token":
            raise DiscoveryPlanError(
                f"seed.queries[{index}].authorization must be public_no_token"
            )
        key = (query.casefold(), subreddit.casefold())
        if key in seen:
            raise DiscoveryPlanError(f"duplicate seed query: {query}")
        seen.add(key)
        if subreddit.casefold() not in {value.casefold() for value in subreddits}:
            subreddits.append(subreddit)
        queries.append(
            {
                "query": query,
                "subreddit": subreddit,
                "sort": sort,
                "timeframe": timeframe,
                "limit": limit,
            }
        )

    sources = {
        "subreddits": [{"name": subreddit, "priority": "high"} for subreddit in subreddits],
        "queries": queries,
        "theme_keywords": [topic],
        "exclude_patterns": list(exclude_patterns),
        "manual_links": [],
        "channels": {
            "manual-import": "manual-import" in raw_channels,
            "public-web-search-receipt": True,
        },
    }
    return sources, queries


def build_discovery_plan_from_seed(
    seed: Mapping[str, Any],
    *,
    batch_id: str,
    channels: Iterable[str] | str | None = None,
) -> dict[str, Any]:
    """Compile a closed batch-local seed file using the normal plan compiler."""
    sources, _ = _validate_seed_plan(seed)
    seed_channels = seed["channels"] if channels is None else channels
    if isinstance(seed_channels, str):
        requested = [part.strip() for part in seed_channels.split(",") if part.strip()]
    else:
        requested = list(seed_channels)
    mapped_channels: list[str] = []
    for channel in requested:
        if channel == SEED_PUBLIC_CHANNEL:
            mapped_channels.append("public-web-search-receipt")
        elif channel == "manual-import":
            mapped_channels.append(channel)
        else:
            raise DiscoveryPlanError(f"unknown seed channel: {channel}")
    return build_discovery_plan(
        sources,
        batch_id=batch_id,
        channels=mapped_channels,
        country=seed["country"],
        locale=seed["locale"],
    )


def build_discovery_plan(
    sources: Mapping[str, Any],
    *,
    batch_id: str,
    channels: Iterable[str] | str | None = None,
    country: str = "US",
    locale: str = "en-US",
) -> dict[str, Any]:
    """Compile the fixed source configuration into a deterministic offline plan."""
    if not isinstance(sources, Mapping):
        raise DiscoveryPlanError("sources configuration must be an object")
    batch_id = _validate_batch_id(batch_id)
    if not isinstance(country, str):
        raise DiscoveryPlanError("country must be a string")
    country = _validate_locale(country.upper(), "country")
    locale = _validate_locale(locale, "locale")
    (
        subreddits,
        queries,
        configured_manual_links,
        configured_channels,
        exclude_patterns,
    ) = _validate_sources(sources)
    selected_channels = _requested_channels(channels, configured_channels)

    subreddit_names = [item["name"] for item in subreddits]
    subreddit_lookup = {name.casefold(): name for name in subreddit_names}
    query_specs: list[dict[str, Any]] = []
    for channel in selected_channels:
        if channel == "manual-import":
            continue
        if not queries:
            continue
        for query_item in queries:
            if channel == "reddit-oauth-search":
                _validate_oauth_query_values(query_item, "OAuth query")
            requested_subreddit = str(query_item.get("subreddit") or "").strip().removeprefix("r/")
            target = requested_subreddit or _targeted_subreddit(query_item["query"])
            if target:
                subreddit = subreddit_lookup.get(target.casefold())
                if subreddit is None:
                    raise DiscoveryPlanError(
                        f"query targets subreddit not present in sources: {target}"
                    )
                targets = [subreddit]
            else:
                targets = subreddit_names
            for subreddit in targets:
                entry = {
                    "entry_type": "query",
                    "query_id": "",
                    "channel": channel,
                    "query": query_item["query"],
                    "subreddit": subreddit,
                    "country": country,
                    "locale": locale,
                    "sort": query_item.get("sort", "relevance"),
                    "timeframe": query_item.get("timeframe", "year"),
                    "limit": query_item.get("limit", 10),
                    "authorization": (
                        "reddit_bearer_token"
                        if channel == "reddit-oauth-search"
                        else "manual_receipt"
                    ),
                }
                entry["query_id"] = _query_id(entry)
                query_specs.append(entry)

    manual_links: list[dict[str, Any]] = []
    if "manual-import" in selected_channels:
        for configured in configured_manual_links:
            entry = {
                **configured,
                "country": country,
                "locale": locale,
            }
            entry["query_id"] = _query_id(entry)
            manual_links.append(entry)

    entries = [*query_specs, *manual_links]
    if not entries and selected_channels != ("manual-import",):
        raise DiscoveryPlanError("discovery plan is empty for the selected channels")
    query_ids = [entry["query_id"] for entry in entries]
    if len(set(query_ids)) != len(query_ids):
        raise DiscoveryPlanError("query_id collision detected")

    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "stage": "plan",
        "state": "planned",
        "country": country,
        "locale": locale,
        "channels": list(selected_channels),
        "subreddits": subreddit_names,
        "fixed_queries": [item["query"] for item in queries],
        "source_config_digest": _digest(sources),
        "source_config_digest_basis": (
            "sha256 of canonical JSON for the validated sources configuration; "
            "the input file is not published in this plan directory"
        ),
        "exclude_patterns": exclude_patterns,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "query_specs": query_specs,
        "manual_links": manual_links,
        "entries": entries,
        "counts": {
            "query_specs": len(query_specs),
            "manual_links": len(manual_links),
            "entries": len(entries),
        },
    }
    plan["plan_digest"] = _digest(plan)
    return plan


def _validate_output_path(output_dir: Path) -> tuple[Path, Path]:
    raw = os.fspath(output_dir)
    if "\0" in raw or any(part == ".." for part in Path(raw).parts):
        raise DiscoveryPlanError("output-dir must not contain path traversal")
    target = Path(raw)
    parent = target.parent
    lexical_target = target if target.is_absolute() else Path.cwd() / target
    probe = Path(lexical_target.anchor)
    anchor_reached = False
    for part in lexical_target.parts:
        if part == lexical_target.anchor:
            continue
        probe /= part
        if probe.is_symlink():
            # macOS commonly exposes /var and /tmp as leading compatibility
            # symlinks.  Once the first real directory is reached, every
            # later lexical component is part of the caller-controlled path
            # and must be free of symlink traversal.
            if anchor_reached:
                raise DiscoveryPlanError("output-dir must not traverse a symlink")
            continue
        if probe.exists():
            anchor_reached = True
    if target.exists() or target.is_symlink():
        raise DiscoveryPlanError("output directory already exists; duplicate batch publication refused")
    return target, parent


def write_discovery_plan(plan: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    """Atomically publish plan.json and manifest.json without overwriting a batch."""
    if not isinstance(plan, Mapping) or plan.get("schema_version") != SCHEMA_VERSION:
        raise DiscoveryPlanError("invalid discovery plan")
    if not plan.get("plan_digest") or plan.get("plan_digest") != _digest({key: value for key, value in plan.items() if key != "plan_digest"}):
        raise DiscoveryPlanError("plan digest is invalid")
    target, parent = _validate_output_path(Path(output_dir))
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(parent)))
    try:
        plan_bytes = _pretty_json(dict(plan))
        plan_path = staging / "plan.json"
        plan_path.write_bytes(plan_bytes)
        plan_artifact = {
            "path": "plan.json",
            "mime": "application/json",
            "size": len(plan_bytes),
            "sha256": _bytes_digest(plan_bytes),
        }
        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "batch_id": plan["batch_id"],
            "stage": "plan",
            "state": "planned",
            "generated_at": plan["generated_at"],
            "started_at": plan["generated_at"],
            "finished_at": plan["generated_at"],
            "waiting_for": None,
            "plan_digest": plan["plan_digest"],
            "source_config_digest": plan["source_config_digest"],
            "source_config_digest_basis": plan["source_config_digest_basis"],
            "counts": dict(plan["counts"]),
            "channels": list(plan["channels"]),
            "adapter_versions": {"planner": SCHEMA_VERSION},
            "output_artifacts": {"plan.json": plan_artifact},
            "artifacts": {"plan.json": plan_artifact},
            "files": ["plan.json", "manifest.json"],
            "limitations": [
                "offline plan compilation only; no network request was made",
                "plan entries require a later adapter or manual receipt stage",
            ],
        }
        manifest["manifest_digest"] = _digest(manifest)
        manifest_bytes = _pretty_json(manifest)
        (staging / "manifest.json").write_bytes(manifest_bytes)
        _publish_staging_directory(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest
