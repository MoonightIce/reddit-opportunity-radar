from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from .canonicalization import canonicalize_reddit_url, is_reddit_thread_url
from .candidate_identity import candidate_id_for_url
from .discovery_plan import (
    REDDIT_SUBREDDIT_PATTERN,
    _bytes_digest,
    _digest,
)
from .discovery_public import (
    PUBLIC_CHANNEL,
    PUBLIC_PROJECTION_BASIS,
    PUBLIC_PROJECTION_SCHEMA,
    PUBLIC_RECEIPT_NAME,
    PUBLIC_RECEIPT_SCHEMA,
    PUBLIC_TEMPLATE_NAME,
    PUBLIC_TEMPLATE_SCHEMA,
    public_template_projection_digest,
)
from .discovery_run import (
    DiscoveryRunError,
    DiscoveryRunResult,
    _artifact,
    _jsonl_bytes,
    _matched_exclude,
    _publish,
    _required_next_steps,
)
from .intake import normalize_row
from .models import CandidatePost, utc_now_iso
from .discovery_run import _validate_query_id, _validate_timezone_string


_RUN_SCHEMA_VERSION = "reddit-opportunity-radar.discovery-run/v1"
_QUERY_SPEC_KEYS = frozenset(
    {
        "query_id",
        "channel",
        "query",
        "subreddit",
        "country",
        "locale",
        "sort",
        "timeframe",
        "limit",
        "authorization",
    }
)
_RECEIPT_KEYS = frozenset(
    {
        "schema_version",
        "batch_id",
        "plan_digest",
        "prior_stage_manifest_digest",
        "provider",
        "actor",
        "observed_at",
        "queries",
    }
)
_RECEIPT_QUERY_KEYS = frozenset({"query_id", "results"})
_RECEIPT_RESULT_REQUIRED_KEYS = frozenset(
    {"source_record_id", "title", "url", "subreddit"}
)
_RECEIPT_RESULT_ALLOWED_KEYS = _RECEIPT_RESULT_REQUIRED_KEYS | {"score", "comments"}
_PUBLIC_RESULT_ORIGIN = "public_web_search_receipt"
_STATUS_VALUES = frozenset({"accepted", "duplicate", "excluded", "invalid"})
_CHANNEL_STATUS_VALUES = frozenset({"pending", "waiting", "completed", "completed_empty"})


class DiscoveryContinueError(DiscoveryRunError):
    """Raised when a public Web Search receipt cannot be safely consumed."""


class _DuplicateJSONKey(ValueError):
    """Raised when a continuation artifact contains an ambiguous JSON object."""


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKey(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _strict_json_loads(data: str) -> Any:
    return json.loads(data, object_pairs_hook=_strict_object)


@dataclass(frozen=True)
class _PriorRun:
    run_dir: Path
    manifest: dict[str, Any]
    manifest_bytes: bytes
    raw_records: list[dict[str, Any]]
    candidate_items: list[dict[str, Any]]
    candidates: list[CandidatePost]
    template: dict[str, Any]
    state: "_PriorDiscoveryState"


@dataclass(frozen=True)
class _ValidatedReceipt:
    payload: dict[str, Any]
    receipt_bytes: bytes
    artifact: dict[str, Any]
    results_by_query_id: dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class _PriorDiscoveryState:
    credentials_status: str
    manual_input_obligation: bool
    expand_query_plan_obligation: bool
    required_next_steps: tuple[str, ...]


def _read_regular(path: Path, label: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise DiscoveryContinueError(f"{label} must be a regular file")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise DiscoveryContinueError(f"could not read {label}") from exc


def _read_json_value(path: Path, label: str) -> tuple[Any, bytes]:
    data = _read_regular(path, label)
    try:
        value = _strict_json_loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, _DuplicateJSONKey) as exc:
        raise DiscoveryContinueError(f"{label} is not valid JSON") from exc
    return value, data


def _read_json(path: Path, label: str) -> tuple[dict[str, Any], bytes]:
    value, data = _read_json_value(path, label)
    if not isinstance(value, dict):
        raise DiscoveryContinueError(f"{label} must contain a JSON object")
    return value, data


def _require_string(value: Any, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise DiscoveryContinueError(
            f"{label} must be {'a string' if allow_empty else 'a non-empty string'}"
        )
    return value.strip()


def _validate_sha(value: Any, label: str) -> str:
    value = _require_string(value, label)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise DiscoveryContinueError(f"{label} is invalid")
    return value


def _validate_descriptor(
    descriptor: Any,
    *,
    expected_name: str,
    expected_mime: str,
    data: bytes,
    label: str,
) -> None:
    if not isinstance(descriptor, dict):
        raise DiscoveryContinueError(f"{label} descriptor is missing")
    if descriptor.get("path") != expected_name:
        raise DiscoveryContinueError(f"{label} path is invalid")
    if descriptor.get("mime") != expected_mime:
        raise DiscoveryContinueError(f"{label} MIME is invalid")
    if descriptor.get("size") != len(data):
        raise DiscoveryContinueError(f"{label} size does not match bytes")
    if descriptor.get("sha256") != _bytes_digest(data):
        raise DiscoveryContinueError(f"{label} digest does not match bytes")


def _validate_input_descriptor(descriptor: Any, label: str) -> None:
    if not isinstance(descriptor, dict):
        raise DiscoveryContinueError(f"{label} descriptor is missing")
    if descriptor.get("mime") != "application/json":
        raise DiscoveryContinueError(f"{label} MIME is invalid")
    if not isinstance(descriptor.get("size"), int) or descriptor["size"] < 0:
        raise DiscoveryContinueError(f"{label} size is invalid")
    _validate_sha(descriptor.get("sha256"), f"{label}.sha256")


def _load_jsonl(path: Path) -> tuple[list[dict[str, Any]], bytes]:
    data = _read_regular(path, path.name)
    records: list[dict[str, Any]] = []
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise DiscoveryContinueError("raw-discovery.jsonl is not UTF-8") from exc
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = _strict_json_loads(line)
        except (json.JSONDecodeError, _DuplicateJSONKey) as exc:
            raise DiscoveryContinueError(
                f"raw-discovery.jsonl line {line_number} is not valid JSON"
            ) from exc
        if not isinstance(value, dict):
            raise DiscoveryContinueError(
                f"raw-discovery.jsonl line {line_number} must be an object"
            )
        records.append(value)
    return records, data


def _validate_raw_records(records: list[dict[str, Any]], batch_id: str) -> dict[str, int]:
    source_record_ids: set[str] = set()
    status_counts = {status: 0 for status in _STATUS_VALUES}
    accepted_urls: set[str] = set()
    for index, record in enumerate(records, start=1):
        label = f"raw-discovery.jsonl[{index}]"
        source_record_id = _require_string(record.get("source_record_id"), f"{label}.source_record_id")
        if source_record_id in source_record_ids:
            raise DiscoveryContinueError("raw-discovery contains duplicate source_record_id")
        source_record_ids.add(source_record_id)
        if record.get("batch_id") != batch_id:
            raise DiscoveryContinueError(f"{label}.batch_id does not match the run")
        _validate_query_id(record.get("query_id"), f"{label}.query_id")
        for field in ("origin", "channel", "source"):
            _require_string(record.get(field), f"{label}.{field}")
        status = record.get("status")
        if status not in _STATUS_VALUES:
            raise DiscoveryContinueError(f"{label}.status is invalid")
        status_counts[status] += 1
        text = record.get("text")
        if text is not None and (not isinstance(text, str) or len(text) > 500):
            raise DiscoveryContinueError(f"{label}.text is not a short summary")
        canonical_url = record.get("canonical_url")
        if canonical_url is not None:
            if not isinstance(canonical_url, str):
                raise DiscoveryContinueError(f"{label}.canonical_url is invalid")
            try:
                if canonicalize_reddit_url(canonical_url) != canonical_url:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise DiscoveryContinueError(f"{label}.canonical_url is not canonical") from exc
            if record.get("url") not in (None, canonical_url):
                raise DiscoveryContinueError(f"{label}.url and canonical_url disagree")
        if status == "accepted":
            if not isinstance(canonical_url, str) or not canonical_url:
                raise DiscoveryContinueError(f"{label}.accepted record lacks canonical_url")
            if record.get("review_status") != "pending" or record.get("access_status") != "unknown":
                raise DiscoveryContinueError(f"{label}.accepted record is beyond the discovery review boundary")
            if record.get("candidate_id") != candidate_id_for_url(canonical_url):
                raise DiscoveryContinueError(f"{label}.candidate_id does not match canonical_url")
            accepted_urls.add(canonical_url)
    return {**status_counts, "accepted_url_count": len(accepted_urls)}


def _validate_discovery_ref(ref: Any, label: str, batch_id: str) -> None:
    if not isinstance(ref, dict):
        raise DiscoveryContinueError(f"{label} must be an object")
    for field in ("source_record_id", "channel", "source", "batch_id"):
        _require_string(ref.get(field), f"{label}.{field}")
    _validate_query_id(ref.get("query_id"), f"{label}.query_id")
    if ref["batch_id"] != batch_id:
        raise DiscoveryContinueError(f"{label}.batch_id does not match the run")


def _validate_prior_candidates(
    items: Any,
    *,
    batch_id: str,
    accepted_raw_records: Mapping[str, dict[str, Any]],
    raw_records_by_id: Mapping[str, dict[str, Any]],
) -> list[CandidatePost]:
    if not isinstance(items, list):
        raise DiscoveryContinueError("candidates.json must contain an array")
    candidates: list[CandidatePost] = []
    seen_urls: set[str] = set()
    for index, item in enumerate(items, start=1):
        label = f"candidates.json[{index}]"
        if not isinstance(item, dict):
            raise DiscoveryContinueError(f"{label} must be an object")
        if item.get("batch_id") != batch_id:
            raise DiscoveryContinueError(f"{label}.batch_id does not match the run")
        if item.get("review_status") != "pending" or item.get("access_status") != "unknown":
            raise DiscoveryContinueError(f"{label} is beyond the discovery review boundary")
        try:
            expected_candidate_id = candidate_id_for_url(item.get("url") or item.get("canonical_url") or "")
        except (TypeError, ValueError) as exc:
            raise DiscoveryContinueError(f"{label}.candidate_id cannot be derived") from exc
        if item.get("candidate_id") != expected_candidate_id:
            raise DiscoveryContinueError(f"{label}.candidate_id does not match its canonical Reddit URL")
        _validate_query_id(item.get("query_id"), f"{label}.query_id")
        source_record_id = _require_string(item.get("source_record_id"), f"{label}.source_record_id")
        accepted_raw = accepted_raw_records.get(source_record_id)
        if not isinstance(accepted_raw, dict):
            raise DiscoveryContinueError(f"{label}.source_record_id is not an accepted raw record")
        refs = item.get("discovery_refs")
        if not isinstance(refs, list) or not refs:
            raise DiscoveryContinueError(f"{label}.discovery_refs is missing")
        ref_ids: set[str] = set()
        for ref_index, ref in enumerate(refs, start=1):
            _validate_discovery_ref(ref, f"{label}.discovery_refs[{ref_index}]", batch_id)
            ref_id = ref["source_record_id"]
            if ref_id in ref_ids:
                raise DiscoveryContinueError(f"{label}.discovery_refs contains duplicate source_record_id")
            ref_ids.add(ref_id)
            raw_ref = raw_records_by_id.get(ref_id)
            if not isinstance(raw_ref, dict) or raw_ref.get("status") not in {"accepted", "duplicate"}:
                raise DiscoveryContinueError(f"{label}.discovery_refs references an invalid raw record")
            for field in (
                "query_id",
                "channel",
                "source",
                "original_query",
                "discovery_method",
                "batch_id",
            ):
                if ref.get(field) != raw_ref.get(field):
                    raise DiscoveryContinueError(
                        f"{label}.discovery_refs[{ref_index}].{field} does not match raw record"
                    )
        try:
            candidate = normalize_row(
                item,
                batch_id=batch_id,
                default_channel="manual-import",
                default_source="prior-stage",
            )
        except (TypeError, ValueError) as exc:
            raise DiscoveryContinueError(f"{label} cannot be normalized") from exc
        if not candidate.provenance_complete:
            raise DiscoveryContinueError(f"{label} has incomplete provenance")
        if item.get("url") != candidate.url or candidate.url in seen_urls:
            raise DiscoveryContinueError(f"{label}.url is not a unique canonical URL")
        if accepted_raw.get("canonical_url") != candidate.url or accepted_raw.get("query_id") != item.get("query_id"):
            raise DiscoveryContinueError(f"{label} does not match its accepted raw record")
        if accepted_raw.get("candidate_id") != candidate.candidate_id:
            raise DiscoveryContinueError(f"{label}.candidate_id does not match its accepted raw record")
        for field in (
            "title",
            "text",
            "subreddit",
            "channel",
            "source",
            "original_query",
            "discovery_method",
            "batch_id",
            "review_status",
            "access_status",
        ):
            if field in accepted_raw and item.get(field) != accepted_raw[field]:
                raise DiscoveryContinueError(f"{label}.{field} does not match its accepted raw record")
        seen_urls.add(candidate.url)
        candidates.append(candidate)
    accepted_raw_urls = {
        record.get("canonical_url") for record in accepted_raw_records.values()
    }
    if seen_urls != accepted_raw_urls:
        raise DiscoveryContinueError("prior raw accepted records and candidates disagree")
    return candidates


def _validate_template(
    template: Mapping[str, Any],
    manifest: Mapping[str, Any],
) -> list[dict[str, Any]]:
    expected_keys = frozenset(
        {
            "schema_version",
            "receipt_kind",
            "batch_id",
            "plan_digest",
            "prior_stage_projection_digest",
            "prior_stage_projection_digest_basis",
            "exclude_patterns",
            "queries",
            "instructions",
        }
    )
    if set(template) != expected_keys:
        raise DiscoveryContinueError("public Web Search template keys are invalid")
    if template.get("schema_version") != PUBLIC_TEMPLATE_SCHEMA:
        raise DiscoveryContinueError("public Web Search template schema is unsupported")
    if template.get("receipt_kind") != "public-web-search":
        raise DiscoveryContinueError("public Web Search template kind is invalid")
    if template.get("batch_id") != manifest.get("batch_id"):
        raise DiscoveryContinueError("template batch_id does not match the run")
    if template.get("plan_digest") != manifest.get("plan_digest"):
        raise DiscoveryContinueError("template plan_digest does not match the run")
    if template.get("prior_stage_projection_digest") != public_template_projection_digest(manifest):
        raise DiscoveryContinueError("template prior-stage projection digest is invalid")
    binding = manifest.get("template_binding")
    if not isinstance(binding, dict):
        raise DiscoveryContinueError("stage manifest template binding is missing")
    if binding.get("schema_version") != PUBLIC_PROJECTION_SCHEMA:
        raise DiscoveryContinueError("stage manifest template binding schema is invalid")
    if binding.get("basis") != PUBLIC_PROJECTION_BASIS:
        raise DiscoveryContinueError("stage manifest template binding basis is invalid")
    if binding.get("sha256") != template.get("prior_stage_projection_digest"):
        raise DiscoveryContinueError("stage manifest and template projection digests disagree")
    if template.get("prior_stage_projection_digest_basis") != PUBLIC_PROJECTION_BASIS:
        raise DiscoveryContinueError("template projection digest basis is invalid")
    patterns = template.get("exclude_patterns")
    if not isinstance(patterns, list) or not all(isinstance(item, str) and item.strip() for item in patterns):
        raise DiscoveryContinueError("template exclude_patterns are invalid")
    if patterns != manifest.get("exclude_patterns"):
        raise DiscoveryContinueError("template exclude_patterns do not match the plan projection")
    _require_string(template.get("instructions"), "template.instructions")
    query_specs = template.get("queries")
    if not isinstance(query_specs, list) or not query_specs:
        raise DiscoveryContinueError("public Web Search template has no queries")
    query_ids: set[str] = set()
    for index, query in enumerate(query_specs, start=1):
        label = f"template.queries[{index}]"
        if not isinstance(query, dict) or set(query) != _QUERY_SPEC_KEYS:
            raise DiscoveryContinueError(f"{label} keys are invalid")
        _validate_query_id(query.get("query_id"), f"{label}.query_id")
        if query["query_id"] in query_ids:
            raise DiscoveryContinueError("template contains duplicate query_id")
        query_ids.add(query["query_id"])
        if query.get("channel") != PUBLIC_CHANNEL:
            raise DiscoveryContinueError(f"{label}.channel is invalid")
        _require_string(query.get("query"), f"{label}.query")
        subreddit = _require_string(query.get("subreddit"), f"{label}.subreddit")
        if not REDDIT_SUBREDDIT_PATTERN.fullmatch(subreddit):
            raise DiscoveryContinueError(f"{label}.subreddit is invalid")
        _require_string(query.get("country"), f"{label}.country")
        _require_string(query.get("locale"), f"{label}.locale")
        _require_string(query.get("sort"), f"{label}.sort")
        _require_string(query.get("timeframe"), f"{label}.timeframe")
        limit = query.get("limit")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise DiscoveryContinueError(f"{label}.limit is invalid")
        if query.get("authorization") != "manual_receipt":
            raise DiscoveryContinueError(f"{label}.authorization is invalid")
    manifest_query_specs = manifest.get("public_query_specs")
    if not isinstance(manifest_query_specs, list) or manifest_query_specs != query_specs:
        raise DiscoveryContinueError("template queries do not match the plan projection")
    return [dict(query) for query in query_specs]


def _validate_prior_channels(manifest: Mapping[str, Any]) -> None:
    channels = manifest.get("channels")
    if not isinstance(channels, list) or not channels:
        raise DiscoveryContinueError("prior stage channels are missing")
    names: list[str] = []
    for index, item in enumerate(channels, start=1):
        label = f"stage-manifest.channels[{index}]"
        if not isinstance(item, dict):
            raise DiscoveryContinueError(f"{label} must be an object")
        channel = _require_string(item.get("channel"), f"{label}.channel")
        if channel not in {"manual-import", "reddit-oauth-search", PUBLIC_CHANNEL}:
            raise DiscoveryContinueError(f"{label}.channel is unsupported")
        if channel in names:
            raise DiscoveryContinueError("prior stage channels contain duplicates")
        names.append(channel)
        status = item.get("status")
        if status not in _CHANNEL_STATUS_VALUES:
            raise DiscoveryContinueError(f"{label}.status is invalid")
        waiting_for = _require_string(item.get("waiting_for"), f"{label}.waiting_for")
        if waiting_for not in {
            "source_credentials",
            "source_receipt",
            "manual_input",
            "expand_query_plan",
            "page_review",
        }:
            raise DiscoveryContinueError(f"{label}.waiting_for is invalid")
        for field in ("executed",):
            if not isinstance(item.get(field), bool):
                raise DiscoveryContinueError(f"{label}.{field} must be boolean")
        for field in ("result_count", "candidate_contribution_count", "accepted_count"):
            value = item.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise DiscoveryContinueError(f"{label}.{field} must be a non-negative integer")
    pending = [name for name, item in zip(names, channels) if item.get("status") == "pending"]
    if manifest.get("pending_channels") != pending:
        raise DiscoveryContinueError("prior stage pending_channels do not match channel status")
    public_channels = [item for item in channels if item.get("channel") == PUBLIC_CHANNEL]
    if len(public_channels) != 1:
        raise DiscoveryContinueError("prior stage must contain exactly one public Web Search channel")
    if public_channels[0].get("status") != "pending" or public_channels[0].get("waiting_for") != "source_receipt":
        raise DiscoveryContinueError("public Web Search channel is not awaiting a receipt")


def _non_negative_count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DiscoveryContinueError(f"{label} must be a non-negative integer")
    return value


def _validate_prior_semantics(
    manifest: Mapping[str, Any],
    *,
    raw_records: list[dict[str, Any]],
    candidates: list[CandidatePost],
) -> _PriorDiscoveryState:
    """Recompute the initial checkpoint obligations from trusted data only."""
    credentials = manifest.get("credentials")
    if not isinstance(credentials, dict) or set(credentials) != {"status", "source"}:
        raise DiscoveryContinueError("prior stage credentials record is invalid")
    credentials_status = credentials.get("status")
    if credentials_status not in {"missing", "available", "not_required"}:
        raise DiscoveryContinueError("prior stage credentials status is invalid")
    if credentials.get("source") != "environment":
        raise DiscoveryContinueError("prior stage credentials source is invalid")

    channels = {
        item["channel"]: item
        for item in manifest["channels"]
    }
    oauth_channel = channels.get("reddit-oauth-search")
    oauth_records = [record for record in raw_records if record.get("origin") == "oauth_search"]
    query_receipts = manifest.get("query_receipts")
    if not isinstance(query_receipts, list):
        raise DiscoveryContinueError("prior stage query_receipts are missing")
    oauth_receipts: list[dict[str, Any]] = []
    seen_receipt_query_ids: set[str] = set()
    for index, receipt in enumerate(query_receipts, start=1):
        label = f"stage-manifest.query_receipts[{index}]"
        if not isinstance(receipt, dict):
            raise DiscoveryContinueError(f"{label} must be an object")
        channel = _require_string(receipt.get("channel"), f"{label}.channel")
        if channel != "reddit-oauth-search":
            raise DiscoveryContinueError(f"{label}.channel is unsupported in the prior checkpoint")
        query_id = _validate_query_id(receipt.get("query_id"), f"{label}.query_id")
        if query_id in seen_receipt_query_ids:
            raise DiscoveryContinueError("prior stage query_receipts contain duplicate query_id")
        seen_receipt_query_ids.add(query_id)
        for field in (
            "started_count",
            "completed_count",
            "empty_count",
            "failed_count",
            "result_count",
            "candidate_contribution_count",
            "accepted_count",
        ):
            _non_negative_count(receipt.get(field), f"{label}.{field}")
        if receipt["candidate_contribution_count"] > receipt["result_count"]:
            raise DiscoveryContinueError(f"{label}.candidate_contribution_count exceeds result_count")
        if receipt["accepted_count"] != receipt["candidate_contribution_count"]:
            raise DiscoveryContinueError(f"{label}.accepted_count disagrees with contribution count")
        if receipt.get("authorization") != "reddit_bearer_token":
            raise DiscoveryContinueError(f"{label}.authorization is invalid")
        requested_limit = receipt.get("requested_limit")
        if isinstance(requested_limit, bool) or not isinstance(requested_limit, int) or not 1 <= requested_limit <= 25:
            raise DiscoveryContinueError(f"{label}.requested_limit is invalid")
        oauth_receipts.append(receipt)

    if oauth_channel is None:
        if credentials_status != "not_required" or oauth_receipts or oauth_records:
            raise DiscoveryContinueError("prior stage has OAuth data without an OAuth channel")
    else:
        if not oauth_receipts:
            raise DiscoveryContinueError("OAuth channel has no query receipts")
        if credentials_status == "missing":
            if oauth_channel.get("status") != "waiting" or oauth_channel.get("waiting_for") != "source_credentials":
                raise DiscoveryContinueError("missing OAuth credentials have an invalid channel state")
            if oauth_channel.get("executed") is not False:
                raise DiscoveryContinueError("missing OAuth credentials must not execute the adapter")
            for receipt in oauth_receipts:
                if (
                    receipt.get("executed") is not False
                    or receipt.get("status") != "waiting_for_source_credentials"
                    or receipt.get("effective_limit") is not None
                    or any(
                        receipt.get(field) != 0
                        for field in (
                            "started_count",
                            "completed_count",
                            "empty_count",
                            "failed_count",
                            "result_count",
                            "candidate_contribution_count",
                            "accepted_count",
                        )
                    )
                ):
                    raise DiscoveryContinueError(
                        "missing OAuth credentials have an executed or non-zero query receipt"
                    )
        elif credentials_status == "available":
            result_count = sum(receipt["result_count"] for receipt in oauth_receipts)
            contribution_count = sum(
                receipt["candidate_contribution_count"] for receipt in oauth_receipts
            )
            expected_status = "completed_empty" if result_count == 0 else "completed"
            expected_waiting = (
                "expand_query_plan"
                if contribution_count == 0 and not candidates
                else "page_review"
            )
            if (
                oauth_channel.get("status") != expected_status
                or oauth_channel.get("waiting_for") != expected_waiting
                or oauth_channel.get("executed") is not True
                or oauth_channel.get("result_count") != result_count
                or oauth_channel.get("candidate_contribution_count") != contribution_count
                or oauth_channel.get("accepted_count") != contribution_count
            ):
                raise DiscoveryContinueError("available OAuth channel disagrees with query receipts")
            for receipt in oauth_receipts:
                if (
                    receipt.get("executed") is not True
                    or receipt.get("status")
                    != ("completed_empty" if receipt["result_count"] == 0 else "completed")
                    or receipt.get("effective_limit") != receipt.get("requested_limit")
                    or receipt["effective_limit"] > 25
                    or receipt.get("failed_count") != 0
                    or receipt.get("completed_count") != 1
                    or receipt.get("started_count") != 1
                    or receipt.get("empty_count") != int(receipt["result_count"] == 0)
                ):
                    raise DiscoveryContinueError("available OAuth query receipt is inconsistent")
            raw_oauth_by_query: dict[str, list[dict[str, Any]]] = {}
            for record in oauth_records:
                raw_oauth_by_query.setdefault(record["query_id"], []).append(record)
            for receipt in oauth_receipts:
                records_for_query = raw_oauth_by_query.get(receipt["query_id"], [])
                if len(records_for_query) != receipt["result_count"]:
                    raise DiscoveryContinueError("OAuth result_count disagrees with raw records")
                accepted_for_query = sum(
                    record.get("status") == "accepted" for record in records_for_query
                )
                if accepted_for_query != receipt["candidate_contribution_count"]:
                    raise DiscoveryContinueError(
                        "OAuth candidate contribution disagrees with raw records"
                    )
        else:
            raise DiscoveryContinueError("OAuth channel cannot use not_required credentials")

    manual_records = [
        record
        for record in raw_records
        if record.get("origin") in {"plan.manual_link", "manual_input"}
    ]
    manual_accepted_count = sum(record.get("status") == "accepted" for record in manual_records)
    manual_invalid_count = sum(record.get("status") == "invalid" for record in manual_records)
    manual_input_obligation = bool(
        "manual-import" in channels
        and (
            not manual_records
            or manual_invalid_count > 0
            or manual_accepted_count == 0
        )
    )
    manual_channel = channels.get("manual-import")
    if manual_channel is None:
        if manual_records:
            raise DiscoveryContinueError("prior stage has manual data without a manual channel")
    else:
        expected_manual_status = "waiting" if manual_input_obligation else "completed"
        expected_manual_waiting = "manual_input" if manual_input_obligation else "page_review"
        if (
            manual_channel.get("status") != expected_manual_status
            or manual_channel.get("waiting_for") != expected_manual_waiting
            or manual_channel.get("executed") != bool(manual_records)
            or manual_channel.get("result_count") != len(manual_records)
            or manual_channel.get("candidate_contribution_count") != manual_accepted_count
            or manual_channel.get("accepted_count") != manual_accepted_count
        ):
            raise DiscoveryContinueError("manual channel disagrees with raw records")

    expand_query_plan_obligation = bool(
        oauth_channel is not None
        and credentials_status == "available"
        and not candidates
        and all(
            receipt.get("executed") is True
            and receipt.get("status") in {"completed", "completed_empty"}
            and receipt.get("candidate_contribution_count") == 0
            for receipt in oauth_receipts
        )
    )
    pending_channels = [
        item["channel"]
        for item in manifest["channels"]
        if item.get("status") == "pending"
    ]
    try:
        derived_steps = _required_next_steps(
            credentials_status="missing" if credentials_status == "missing" else "not_required",
            pending_channels=pending_channels,
            manual_input_obligation=manual_input_obligation,
            expand_query_plan_obligation=expand_query_plan_obligation,
            accepted_count=len(candidates),
        )
    except DiscoveryRunError as exc:
        raise DiscoveryContinueError(str(exc)) from exc
    if manifest.get("required_next_steps") != derived_steps:
        raise DiscoveryContinueError("prior stage required_next_steps do not match verified obligations")
    if manifest.get("waiting_for") != derived_steps[0] or manifest.get("state") != f"waiting_for_{derived_steps[0]}":
        raise DiscoveryContinueError("prior stage state does not match verified obligations")
    if credentials_status == "missing" and "source_credentials" not in derived_steps:
        raise DiscoveryContinueError("missing OAuth credentials must remain an explicit obligation")
    return _PriorDiscoveryState(
        credentials_status=credentials_status,
        manual_input_obligation=manual_input_obligation,
        expand_query_plan_obligation=expand_query_plan_obligation,
        required_next_steps=tuple(derived_steps),
    )


def _validate_prior_run(run_dir: Path) -> _PriorRun:
    if run_dir.is_symlink() or not run_dir.is_dir():
        raise DiscoveryContinueError("run-dir must be a regular directory")
    manifest, manifest_bytes = _read_json(run_dir / "stage-manifest.json", "stage-manifest.json")
    if manifest.get("schema_version") != _RUN_SCHEMA_VERSION:
        raise DiscoveryContinueError("prior stage manifest schema is unsupported")
    if manifest.get("stage") != "discover":
        raise DiscoveryContinueError("prior stage manifest stage is invalid")
    batch_id = _require_string(manifest.get("batch_id"), "stage-manifest.batch_id")
    _validate_sha(manifest.get("plan_digest"), "stage-manifest.plan_digest")
    _validate_sha(manifest.get("source_config_digest"), "stage-manifest.source_config_digest")
    exclude_patterns = manifest.get("exclude_patterns")
    if not isinstance(exclude_patterns, list) or not all(
        isinstance(item, str) and item.strip() for item in exclude_patterns
    ):
        raise DiscoveryContinueError("stage-manifest.exclude_patterns are invalid")
    public_query_specs = manifest.get("public_query_specs")
    if not isinstance(public_query_specs, list) or not public_query_specs:
        raise DiscoveryContinueError("stage-manifest public query projection is missing")
    if manifest.get("waiting_for") not in {"source_receipt", "manual_input", "page_review", "expand_query_plan", "source_credentials"}:
        raise DiscoveryContinueError("prior stage manifest waiting_for is invalid")
    waiting_for = manifest["waiting_for"]
    if manifest.get("state") != f"waiting_for_{waiting_for}":
        raise DiscoveryContinueError("prior stage manifest state does not match waiting_for")
    for field in ("generated_at", "started_at", "finished_at"):
        _validate_timezone_string(manifest.get(field), f"stage-manifest.{field}")
    required_steps = manifest.get("required_next_steps")
    if not isinstance(required_steps, list) or not all(isinstance(item, str) for item in required_steps):
        raise DiscoveryContinueError("prior stage required_next_steps are invalid")
    if "source_receipt" not in required_steps:
        raise DiscoveryContinueError("prior stage has no public receipt obligation")
    if not required_steps or required_steps[0] != waiting_for:
        raise DiscoveryContinueError("prior stage waiting obligation is not the first required step")
    if manifest.get("manifest_digest") != _digest(
        {key: value for key, value in manifest.items() if key != "manifest_digest"}
    ):
        raise DiscoveryContinueError("prior stage manifest digest does not match content")
    input_artifacts = manifest.get("input_artifacts")
    if not isinstance(input_artifacts, dict):
        raise DiscoveryContinueError("prior stage input artifacts are missing")
    _validate_input_descriptor(input_artifacts.get("plan.json"), "prior plan.json")
    _validate_input_descriptor(input_artifacts.get("manifest.json"), "prior plan manifest.json")
    artifacts = manifest.get("artifacts")
    output_artifacts = manifest.get("output_artifacts")
    if not isinstance(artifacts, dict) or not isinstance(output_artifacts, dict):
        raise DiscoveryContinueError("prior stage output artifacts are missing")
    if artifacts != output_artifacts:
        raise DiscoveryContinueError("prior stage artifact projections disagree")
    if set(artifacts) != {"raw-discovery.jsonl", "candidates.json", PUBLIC_TEMPLATE_NAME}:
        raise DiscoveryContinueError("prior stage public artifacts are incomplete")
    expected_files = ["raw-discovery.jsonl", "candidates.json", PUBLIC_TEMPLATE_NAME, "stage-manifest.json"]
    if manifest.get("files") != expected_files:
        raise DiscoveryContinueError("prior stage files are invalid")
    _validate_prior_channels(manifest)
    raw_records, raw_bytes = _load_jsonl(run_dir / "raw-discovery.jsonl")
    raw_counts = _validate_raw_records(raw_records, batch_id)
    candidates_value, candidates_bytes = _read_json_value(
        run_dir / "candidates.json", "candidates.json"
    )
    _validate_descriptor(
        artifacts["raw-discovery.jsonl"],
        expected_name="raw-discovery.jsonl",
        expected_mime="application/jsonl",
        data=raw_bytes,
        label="prior raw-discovery.jsonl",
    )
    _validate_descriptor(
        artifacts["candidates.json"],
        expected_name="candidates.json",
        expected_mime="application/json",
        data=candidates_bytes,
        label="prior candidates.json",
    )
    template, template_bytes = _read_json(run_dir / PUBLIC_TEMPLATE_NAME, PUBLIC_TEMPLATE_NAME)
    _validate_descriptor(
        artifacts[PUBLIC_TEMPLATE_NAME],
        expected_name=PUBLIC_TEMPLATE_NAME,
        expected_mime="application/json",
        data=template_bytes,
        label="prior public template",
    )
    _validate_template(template, manifest)
    candidate_items = candidates_value if isinstance(candidates_value, list) else None
    accepted_raw_records = {
        record["source_record_id"]: record
        for record in raw_records
        if record.get("status") == "accepted"
    }
    raw_records_by_id = {
        record["source_record_id"]: record
        for record in raw_records
    }
    candidates = _validate_prior_candidates(
        candidate_items,
        batch_id=batch_id,
        accepted_raw_records=accepted_raw_records,
        raw_records_by_id=raw_records_by_id,
    )
    counts = manifest.get("counts")
    if not isinstance(counts, dict):
        raise DiscoveryContinueError("prior stage counts are missing")
    expected_counts = {
        "input_count": len(raw_records),
        "accepted_count": len(candidates),
        "candidate_count": len(candidates),
        "duplicate_count": raw_counts["duplicate"],
        "excluded_count": raw_counts["excluded"],
        "invalid_count": raw_counts["invalid"],
    }
    if counts != expected_counts:
        raise DiscoveryContinueError("prior stage counts do not match artifacts")
    prior_state = _validate_prior_semantics(
        manifest,
        raw_records=raw_records,
        candidates=candidates,
    )
    return _PriorRun(
        run_dir=run_dir,
        manifest=manifest,
        manifest_bytes=manifest_bytes,
        raw_records=raw_records,
        candidate_items=copy.deepcopy(candidate_items),
        candidates=candidates,
        template=template,
        state=prior_state,
    )


def _validate_receipt_result(
    result: Any,
    *,
    label: str,
    query_spec: Mapping[str, Any],
    source_record_ids: set[str],
) -> dict[str, Any]:
    if not isinstance(result, dict) or not _RECEIPT_RESULT_REQUIRED_KEYS <= set(result) <= _RECEIPT_RESULT_ALLOWED_KEYS:
        raise DiscoveryContinueError(f"{label} keys are invalid")
    source_record_id = _require_string(result.get("source_record_id"), f"{label}.source_record_id")
    if source_record_id in source_record_ids:
        raise DiscoveryContinueError(
            "receipt source_record_id duplicates a prior or receipt record"
        )
    source_record_ids.add(source_record_id)
    title = _require_string(result.get("title"), f"{label}.title")
    if len(title) > 500:
        raise DiscoveryContinueError(f"{label}.title is too long")
    url = _require_string(result.get("url"), f"{label}.url")
    try:
        canonical = canonicalize_reddit_url(url)
    except (TypeError, ValueError) as exc:
        raise DiscoveryContinueError(f"{label}.url is invalid") from exc
    if canonical != url or not is_reddit_thread_url(url):
        raise DiscoveryContinueError(f"{label}.url must be a canonical Reddit thread URL")
    subreddit = _require_string(result.get("subreddit"), f"{label}.subreddit")
    if not REDDIT_SUBREDDIT_PATTERN.fullmatch(subreddit):
        raise DiscoveryContinueError(f"{label}.subreddit is invalid")
    path_parts = [part for part in urlsplit(url).path.split("/") if part]
    if len(path_parts) < 4 or path_parts[0].casefold() != "r" or path_parts[1].casefold() != subreddit.casefold():
        raise DiscoveryContinueError(f"{label}.subreddit does not match URL")
    if subreddit.casefold() != query_spec["subreddit"].casefold():
        raise DiscoveryContinueError(f"{label}.subreddit does not match QuerySpec")
    for field in ("score", "comments"):
        if field in result:
            value = result[field]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise DiscoveryContinueError(f"{label}.{field} must be a non-negative integer")
    return {
        "source_record_id": source_record_id,
        "title": title,
        "url": url,
        "subreddit": subreddit,
        **{field: result[field] for field in ("score", "comments") if field in result},
    }


def _validate_receipt(
    receipt_path: Path,
    prior: _PriorRun,
    query_specs: list[dict[str, Any]],
) -> _ValidatedReceipt:
    receipt, receipt_bytes = _read_json(receipt_path, "public Web Search receipt")
    if set(receipt) != _RECEIPT_KEYS:
        raise DiscoveryContinueError("public Web Search receipt keys are invalid")
    if receipt.get("schema_version") != PUBLIC_RECEIPT_SCHEMA:
        raise DiscoveryContinueError("public Web Search receipt schema is unsupported")
    manifest = prior.manifest
    if receipt.get("batch_id") != manifest["batch_id"]:
        raise DiscoveryContinueError("receipt batch_id does not match the prior run")
    if receipt.get("plan_digest") != manifest["plan_digest"]:
        raise DiscoveryContinueError("receipt plan_digest does not match the prior run")
    if receipt.get("prior_stage_manifest_digest") != manifest["manifest_digest"]:
        raise DiscoveryContinueError("receipt prior_stage_manifest_digest does not match the prior run")
    _require_string(receipt.get("provider"), "receipt.provider")
    actor = receipt.get("actor")
    if not isinstance(actor, dict) or set(actor) != {"actor_type", "actor_id"}:
        raise DiscoveryContinueError("receipt.actor is invalid")
    _require_string(actor.get("actor_type"), "receipt.actor.actor_type")
    _require_string(actor.get("actor_id"), "receipt.actor.actor_id")
    _validate_timezone_string(receipt.get("observed_at"), "receipt.observed_at")
    raw_queries = receipt.get("queries")
    if not isinstance(raw_queries, list):
        raise DiscoveryContinueError("receipt.queries must be a list")
    plan_by_id = {query["query_id"]: query for query in query_specs}
    if len(raw_queries) != len(plan_by_id):
        raise DiscoveryContinueError("receipt must cover every pending public query exactly once")
    results_by_query_id: dict[str, list[dict[str, Any]]] = {}
    source_record_ids = {
        record["source_record_id"]
        for record in prior.raw_records
        if isinstance(record.get("source_record_id"), str)
    }
    for index, item in enumerate(raw_queries, start=1):
        label = f"receipt.queries[{index}]"
        if not isinstance(item, dict) or set(item) != _RECEIPT_QUERY_KEYS:
            raise DiscoveryContinueError(f"{label} keys are invalid")
        query_id = _validate_query_id(item.get("query_id"), f"{label}.query_id")
        if query_id not in plan_by_id or query_id in results_by_query_id:
            raise DiscoveryContinueError("receipt query coverage is not an exact pending-plan match")
        results = item.get("results")
        if not isinstance(results, list):
            raise DiscoveryContinueError(f"{label}.results must be a list")
        limit = plan_by_id[query_id]["limit"]
        if len(results) > limit:
            raise DiscoveryContinueError(
                f"{label}.results exceeds QuerySpec limit {limit}"
            )
        results_by_query_id[query_id] = [
            _validate_receipt_result(
                result,
                label=f"{label}.results[{result_index}]",
                query_spec=plan_by_id[query_id],
                source_record_ids=source_record_ids,
            )
            for result_index, result in enumerate(results, start=1)
        ]
    if set(results_by_query_id) != set(plan_by_id):
        raise DiscoveryContinueError("receipt is missing a pending public query")
    return _ValidatedReceipt(
        payload=receipt,
        receipt_bytes=receipt_bytes,
        artifact=_artifact(PUBLIC_RECEIPT_NAME, receipt_bytes, "application/json"),
        results_by_query_id=results_by_query_id,
    )


def _public_ref(
    result: Mapping[str, Any],
    query_spec: Mapping[str, Any],
    *,
    provider: str,
    batch_id: str,
) -> dict[str, Any]:
    return {
        "source_record_id": result["source_record_id"],
        "origin": _PUBLIC_RESULT_ORIGIN,
        "query_id": query_spec["query_id"],
        "channel": PUBLIC_CHANNEL,
        "source": f"public-web-search:{provider}",
        "original_query": query_spec["query"],
        "discovery_method": "public-web-search-receipt",
        "adapter_query": "",
        "batch_id": batch_id,
    }


def _new_query_receipts(
    query_specs: list[dict[str, Any]],
    receipt: _ValidatedReceipt,
    contributions: Mapping[str, int],
) -> list[dict[str, Any]]:
    observed_at = receipt.payload["observed_at"]
    provider = receipt.payload["provider"]
    result_receipts: list[dict[str, Any]] = []
    for query_spec in query_specs:
        results = receipt.results_by_query_id[query_spec["query_id"]]
        result_count = len(results)
        contribution_count = contributions.get(query_spec["query_id"], 0)
        result_receipts.append(
            {
                "query_id": query_spec["query_id"],
                "channel": PUBLIC_CHANNEL,
                "subreddit": query_spec["subreddit"],
                "original_query": query_spec["query"],
                "adapter_query": query_spec["query"],
                "sort": query_spec["sort"],
                "timeframe": query_spec["timeframe"],
                "requested_limit": query_spec["limit"],
                "effective_limit": query_spec["limit"],
                "authorization": query_spec["authorization"],
                "executed": True,
                "status": "completed_empty" if result_count == 0 else "completed",
                "started_at": observed_at,
                "completed_at": observed_at,
                "observed_at": observed_at,
                "provider": provider,
                "started_count": 1,
                "completed_count": 1,
                "empty_count": int(result_count == 0),
                "failed_count": 0,
                "result_count": result_count,
                "candidate_contribution_count": contribution_count,
                "accepted_count": contribution_count,
            }
        )
    return result_receipts


def _build_continue_manifest(
    prior: _PriorRun,
    *,
    receipt: _ValidatedReceipt,
    query_receipts: list[dict[str, Any]],
    channels: list[dict[str, Any]],
    counts: dict[str, int],
    state: str,
    waiting_for: str,
    required_next_steps: list[str],
    raw_bytes: bytes,
    candidate_bytes: bytes,
    generated_at: str,
) -> dict[str, Any]:
    prior_manifest = prior.manifest
    raw_artifact = _artifact("raw-discovery.jsonl", raw_bytes, "application/jsonl")
    candidate_artifact = _artifact("candidates.json", candidate_bytes, "application/json")
    receipt_artifact = dict(receipt.artifact)
    manifest: dict[str, Any] = {
        "schema_version": _RUN_SCHEMA_VERSION,
        "batch_id": prior_manifest["batch_id"],
        "stage": "discover",
        "state": state,
        "waiting_for": waiting_for,
        "generated_at": generated_at,
        "started_at": generated_at,
        "finished_at": generated_at,
        "plan_digest": prior_manifest["plan_digest"],
        "source_config_digest": prior_manifest["source_config_digest"],
        "country": prior_manifest["country"],
        "locale": prior_manifest["locale"],
        "exclude_patterns": copy.deepcopy(prior_manifest["exclude_patterns"]),
        "public_query_specs": copy.deepcopy(prior_manifest["public_query_specs"]),
        "input_artifacts": copy.deepcopy(prior_manifest["input_artifacts"]),
        "adapter_versions": copy.deepcopy(prior_manifest.get("adapter_versions", {})),
        "query_receipts": query_receipts,
        "credentials": copy.deepcopy(prior_manifest.get("credentials", {"status": "not_required", "source": "environment"})),
        "channels": channels,
        "pending_channels": [item["channel"] for item in channels if item.get("status") == "pending"],
        "counts": counts,
        "artifacts": {
            "raw-discovery.jsonl": raw_artifact,
            "candidates.json": candidate_artifact,
            PUBLIC_RECEIPT_NAME: receipt_artifact,
        },
        "output_artifacts": {
            "raw-discovery.jsonl": raw_artifact,
            "candidates.json": candidate_artifact,
            PUBLIC_RECEIPT_NAME: receipt_artifact,
        },
        "files": [
            "raw-discovery.jsonl",
            "candidates.json",
            PUBLIC_RECEIPT_NAME,
            "stage-manifest.json",
        ],
        "required_next_steps": required_next_steps,
        "limitations": [
            *prior_manifest.get("limitations", []),
            "public Web Search receipt was validated and imported; the CLI did not search the web",
        ],
        "prior_stage": {
            "stage": prior_manifest["stage"],
            "state": prior_manifest["state"],
            "manifest_digest": prior_manifest["manifest_digest"],
            "projection_digest": public_template_projection_digest(prior_manifest),
            "input_artifacts": copy.deepcopy(prior_manifest.get("input_artifacts", {})),
            "artifacts": copy.deepcopy(prior_manifest["artifacts"]),
            "output_artifacts": copy.deepcopy(prior_manifest["output_artifacts"]),
            "files": copy.deepcopy(prior_manifest.get("files", [])),
        },
        "receipt": {
            "schema_version": PUBLIC_RECEIPT_SCHEMA,
            "provider": receipt.payload["provider"],
            "actor": copy.deepcopy(receipt.payload["actor"]),
            "observed_at": receipt.payload["observed_at"],
        },
    }
    manifest["adapter_versions"]["public-web-search-receipt"] = "PublicWebSearchReceipt/v1"
    manifest["adapter_versions"]["runner"] = _RUN_SCHEMA_VERSION
    prior_stage_manifest_descriptor = {
        "scope": "prior discovery run stage-manifest.json",
        "mime": "application/json",
        "size": len(prior.manifest_bytes),
        "sha256": _bytes_digest(prior.manifest_bytes),
    }
    manifest["input_artifacts"]["prior-stage-manifest.json"] = prior_stage_manifest_descriptor
    manifest["input_artifacts"][PUBLIC_RECEIPT_NAME] = receipt_artifact
    manifest["manifest_digest"] = _digest(manifest)
    return manifest


def continue_public_web_search(
    run_dir: Path,
    receipt: Path,
    output_dir: Path,
    *,
    receipt_kind: str = "public-web-search",
) -> DiscoveryRunResult:
    """Validate one public receipt and publish a new merged discovery projection."""
    if receipt_kind != "public-web-search":
        raise DiscoveryContinueError("only public-web-search receipts are supported in P0-2c")
    prior = _validate_prior_run(Path(run_dir))
    query_specs = _validate_template(prior.template, prior.manifest)
    validated_receipt = _validate_receipt(Path(receipt), prior, query_specs)
    provider = validated_receipt.payload["provider"]
    merged_items = copy.deepcopy(prior.candidate_items)
    by_url = {item["url"]: item for item in merged_items}
    seen_urls = set(by_url)
    new_raw_records = []
    contributions: dict[str, int] = {query["query_id"]: 0 for query in query_specs}
    new_duplicate_count = 0
    new_excluded_count = 0
    for query_spec in query_specs:
        for result in validated_receipt.results_by_query_id[query_spec["query_id"]]:
            ref = _public_ref(
                result,
                query_spec,
                provider=provider,
                batch_id=prior.manifest["batch_id"],
            )
            candidate = normalize_row(
                {
                    "title": result["title"],
                    "url": result["url"],
                    "subreddit": result["subreddit"],
                    "text": "",
                    "source": ref["source"],
                    "channel": PUBLIC_CHANNEL,
                    "original_query": query_spec["query"],
                    "discovery_method": "public-web-search-receipt",
                    "batch_id": prior.manifest["batch_id"],
                    "collected_at": validated_receipt.payload["observed_at"],
                    "review_status": "pending",
                    "access_status": "unknown",
                    "score": result.get("score"),
                    "comments": result.get("comments"),
                },
                batch_id=prior.manifest["batch_id"],
                default_channel=PUBLIC_CHANNEL,
                default_source=ref["source"],
            )
            raw = {
                **ref,
                "url": candidate.url,
                "canonical_url": candidate.url,
                "candidate_id": candidate.candidate_id,
                "title": candidate.title,
                "text": "",
                "review_status": "pending",
                "access_status": "unknown",
            }
            if candidate.url in seen_urls:
                new_duplicate_count += 1
                raw["status"] = "duplicate"
                raw["reason"] = "duplicate canonical URL"
                by_url[candidate.url].setdefault("discovery_refs", []).append(ref)
            elif (matched_pattern := _matched_exclude(candidate, prior.template["exclude_patterns"])):
                new_excluded_count += 1
                raw["status"] = "excluded"
                raw["reason"] = f"exclude_pattern:{matched_pattern}"
            else:
                raw["status"] = "accepted"
                seen_urls.add(candidate.url)
                contributions[query_spec["query_id"]] += 1
                item = candidate.as_dict()
                item["canonical_url"] = candidate.url
                item["query_id"] = query_spec["query_id"]
                item["source_record_id"] = result["source_record_id"]
                item["discovery_refs"] = [ref]
                merged_items.append(item)
                by_url[candidate.url] = item
            new_raw_records.append(raw)

    raw_records = [*copy.deepcopy(prior.raw_records), *new_raw_records]
    raw_bytes = _jsonl_bytes(raw_records)
    candidate_bytes = (
        json.dumps(merged_items, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    query_receipts = [
        *copy.deepcopy(prior.manifest.get("query_receipts", [])),
        *_new_query_receipts(query_specs, validated_receipt, contributions),
    ]
    public_result_count = sum(
        len(validated_receipt.results_by_query_id[query["query_id"]]) for query in query_specs
    )
    public_contribution_count = sum(contributions.values())
    merged_count = len(merged_items)
    all_receipts_executed = bool(query_receipts) and all(
        item.get("executed") and item.get("status") in {"completed", "completed_empty"}
        for item in query_receipts
    )
    all_receipts_unusable = all_receipts_executed and all(
        item.get("candidate_contribution_count", 0) == 0 for item in query_receipts
    )
    expand_query_plan = merged_count == 0 and all_receipts_unusable
    channels = copy.deepcopy(prior.manifest.get("channels", []))
    for index, channel in enumerate(channels):
        if channel.get("channel") != PUBLIC_CHANNEL:
            continue
        channel["status"] = "completed_empty" if public_result_count == 0 else "completed"
        channel["waiting_for"] = "expand_query_plan" if expand_query_plan else "page_review"
        channel["reason"] = (
            "public receipt results produced no usable unique candidates; expand the query plan"
            if expand_query_plan
            else "public Web Search receipt imported; page review remains required"
        )
        channel["executed"] = True
        channel["result_count"] = public_result_count
        channel["candidate_contribution_count"] = public_contribution_count
        channel["accepted_count"] = public_contribution_count
        channels[index] = channel
    pending_channels = [channel["channel"] for channel in channels if channel.get("status") == "pending"]
    source_credentials = prior.state.credentials_status == "missing"
    manual_input = prior.state.manual_input_obligation
    required_next_steps = _required_next_steps(
        credentials_status="missing" if source_credentials else "not_required",
        pending_channels=pending_channels,
        manual_input_obligation=manual_input,
        expand_query_plan_obligation=expand_query_plan,
        accepted_count=merged_count,
    )
    waiting_for = required_next_steps[0]
    state = f"waiting_for_{waiting_for}"
    prior_counts = prior.manifest["counts"]
    counts = {
        "input_count": prior_counts["input_count"] + public_result_count,
        "accepted_count": merged_count,
        "candidate_count": merged_count,
        "duplicate_count": prior_counts["duplicate_count"] + new_duplicate_count,
        "excluded_count": prior_counts["excluded_count"] + new_excluded_count,
        "invalid_count": prior_counts["invalid_count"],
    }
    generated_at = utc_now_iso()
    manifest = _build_continue_manifest(
        prior,
        receipt=validated_receipt,
        query_receipts=query_receipts,
        channels=channels,
        counts=counts,
        state=state,
        waiting_for=waiting_for,
        required_next_steps=required_next_steps,
        raw_bytes=raw_bytes,
        candidate_bytes=candidate_bytes,
        generated_at=generated_at,
    )
    page_review_template_bytes = None
    if manifest["required_next_steps"] == ["page_review"]:
        from .page_review import attach_page_review_template

        page_review_template_bytes = attach_page_review_template(manifest, merged_items)
    try:
        _publish(
            Path(output_dir),
            raw_bytes=raw_bytes,
            candidate_bytes=candidate_bytes,
            manifest=manifest,
            receipt_bytes=validated_receipt.receipt_bytes,
            page_review_template_bytes=page_review_template_bytes,
        )
    except DiscoveryRunError as exc:
        raise DiscoveryContinueError(str(exc)) from exc
    return DiscoveryRunResult(output_dir=Path(output_dir), stage_manifest=manifest)
