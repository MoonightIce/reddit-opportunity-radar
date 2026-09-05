from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol

from .discovery_plan import (
    DiscoveryPlanError,
    MANIFEST_SCHEMA_VERSION,
    OAUTH_MAX_LIMIT,
    OAUTH_SORTS,
    OAUTH_TIMEFRAMES,
    REDDIT_SUBREDDIT_PATTERN,
    SCHEMA_VERSION,
    SUPPORTED_CHANNELS,
    _bytes_digest,
    _digest,
    _query_id,
    _publish_staging_directory,
    _validate_batch_id,
    _validate_output_path,
)
from .intake import AdapterContext, AdapterError, ManualBatchAdapter, dedupe_and_exclude, normalize_row
from .canonicalization import canonicalize_reddit_url
from .discovery_oauth import RedditOAuthDiscoveryAdapter, adapter_query_for, validate_oauth_query_spec
from .discovery_public import (
    PUBLIC_RECEIPT_NAME,
    attach_public_web_search_template,
    public_query_projection,
)
from .models import CandidatePost, utc_now_iso
from .reddit_api import RedditApiConfigError, require_bearer_token


RUN_SCHEMA_VERSION = "reddit-opportunity-radar.discovery-run/v1"
MANUAL_CHANNEL = "manual-import"
_QUERY_ID_PATTERN = re.compile(r"^q_[0-9a-f]{64}$")
_PLAN_KEYS = frozenset(
    {
        "schema_version",
        "batch_id",
        "stage",
        "state",
        "country",
        "locale",
        "channels",
        "subreddits",
        "fixed_queries",
        "source_config_digest",
        "source_config_digest_basis",
        "exclude_patterns",
        "generated_at",
        "query_specs",
        "manual_links",
        "entries",
        "counts",
        "plan_digest",
    }
)
_PLAN_MANIFEST_KEYS = frozenset(
    {
        "schema_version",
        "batch_id",
        "stage",
        "state",
        "generated_at",
        "started_at",
        "finished_at",
        "waiting_for",
        "plan_digest",
        "source_config_digest",
        "source_config_digest_basis",
        "counts",
        "channels",
        "adapter_versions",
        "output_artifacts",
        "artifacts",
        "files",
        "limitations",
        "manifest_digest",
    }
)
_QUERY_SPEC_KEYS = frozenset(
    {
        "entry_type",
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
_MANUAL_LINK_KEYS = frozenset(
    {
        "entry_type",
        "query_id",
        "url",
        "subreddit",
        "title",
        "original_query",
        "discovery_method",
        "source",
        "channel",
        "country",
        "locale",
    }
)
_PLAN_COUNTS_KEYS = frozenset({"query_specs", "manual_links", "entries"})
_STRING_FIELDS = (
    "title",
    "url",
    "canonical_url",
    "subreddit",
    "text",
    "source",
    "channel",
    "original_query",
    "discovery_method",
    "batch_id",
    "collected_at",
    "review_status",
    "access_status",
    "created_at",
    "query_id",
)


class DiscoveryRunError(ValueError):
    """Raised when an offline discovery run cannot be verified or published."""


class OAuthDiscoveryAdapter(Protocol):
    """Testable seam for one approved Reddit OAuth QuerySpec execution."""

    def discover(
        self,
        query_spec: Mapping[str, Any],
        bearer_token: str,
    ) -> Iterable[Mapping[str, Any] | CandidatePost]:
        ...


@dataclass(frozen=True)
class DiscoveryRunResult:
    output_dir: Path
    stage_manifest: dict[str, Any]


@dataclass(frozen=True)
class _ValidatedPlan:
    plan: dict[str, Any]
    plan_bytes: bytes
    manifest_artifact: dict[str, Any]


@dataclass(frozen=True)
class _SourceRecord:
    source_record_id: str
    origin: str
    query_id: str
    row: dict[str, Any]


@dataclass(frozen=True)
class _ManualInput:
    rows: list[dict[str, Any]]
    data: bytes
    suffix: str


def _load_json_object(path: Path, label: str) -> tuple[dict[str, Any], bytes]:
    if path.is_symlink() or not path.is_file():
        raise DiscoveryRunError(f"{label} must be a regular file")
    try:
        data = path.read_bytes()
        value = json.loads(data.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DiscoveryRunError(f"could not read {label}") from exc
    if not isinstance(value, dict):
        raise DiscoveryRunError(f"{label} must contain a JSON object")
    return value, data


def _validate_artifact_descriptor(
    descriptor: Any,
    *,
    expected_name: str,
    actual_bytes: bytes,
    label: str,
) -> dict[str, Any]:
    if not isinstance(descriptor, dict):
        raise DiscoveryRunError(f"{label} artifact descriptor is missing")
    if descriptor.get("path") != expected_name:
        raise DiscoveryRunError(f"{label} artifact path is invalid")
    if descriptor.get("mime") != "application/json":
        raise DiscoveryRunError(f"{label} artifact MIME is invalid")
    if descriptor.get("size") != len(actual_bytes):
        raise DiscoveryRunError(f"{label} artifact size does not match bytes")
    if descriptor.get("sha256") != _bytes_digest(actual_bytes):
        raise DiscoveryRunError(f"{label} artifact digest does not match bytes")
    return descriptor


def _require_exact_keys(value: Mapping[str, Any], expected: frozenset[str], label: str) -> None:
    actual = set(value)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        detail = []
        if missing:
            detail.append(f"missing {missing}")
        if extra:
            detail.append(f"unexpected {extra}")
        raise DiscoveryRunError(f"{label} keys are invalid: {', '.join(detail)}")


def _required_string(value: Any, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise DiscoveryRunError(f"{label} must be a {'string' if allow_empty else 'non-empty string'}")
    return value.strip()


def _validate_timezone_string(value: Any, label: str) -> None:
    parsed = _required_string(value, label)
    try:
        timestamp = datetime.fromisoformat(parsed)
    except ValueError as exc:
        raise DiscoveryRunError(f"{label} must be ISO-8601") from exc
    if timestamp.tzinfo is None:
        raise DiscoveryRunError(f"{label} must include a timezone")


def _validate_query_id(value: Any, label: str) -> str:
    query_id = _required_string(value, label)
    if not _QUERY_ID_PATTERN.fullmatch(query_id):
        raise DiscoveryRunError(f"{label} is not a controlled query id")
    return query_id


def _validate_plan_entry(
    entry: Any,
    *,
    label: str,
    plan: Mapping[str, Any],
    entry_type: str,
) -> None:
    if not isinstance(entry, dict):
        raise DiscoveryRunError(f"{label} must be an object")
    expected_keys = _QUERY_SPEC_KEYS if entry_type == "query" else _MANUAL_LINK_KEYS
    _require_exact_keys(entry, expected_keys, label)
    if entry.get("entry_type") != entry_type:
        raise DiscoveryRunError(f"{label}.entry_type is invalid")
    query_id = _validate_query_id(entry.get("query_id"), f"{label}.query_id")
    if query_id != _query_id(entry):
        raise DiscoveryRunError(f"{label}.query_id does not match its canonical entry")
    channel = _required_string(entry.get("channel"), f"{label}.channel")
    if channel not in plan["channels"]:
        raise DiscoveryRunError(f"{label}.channel is not enabled by the plan")
    if entry_type == "query":
        if channel == MANUAL_CHANNEL:
            raise DiscoveryRunError(f"{label}.query channel is invalid")
        _required_string(entry.get("query"), f"{label}.query")
        subreddit = _required_string(entry.get("subreddit"), f"{label}.subreddit")
        if not REDDIT_SUBREDDIT_PATTERN.fullmatch(subreddit):
            raise DiscoveryRunError(f"{label}.subreddit is invalid")
        if subreddit not in plan["subreddits"]:
            raise DiscoveryRunError(f"{label}.subreddit is not in the plan")
        if entry["query"] not in plan["fixed_queries"]:
            raise DiscoveryRunError(f"{label}.query is not in fixed_queries")
        sort = _required_string(entry.get("sort"), f"{label}.sort")
        timeframe = _required_string(entry.get("timeframe"), f"{label}.timeframe")
        limit = entry.get("limit")
        max_limit = OAUTH_MAX_LIMIT if channel == "reddit-oauth-search" else 100
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= max_limit:
            raise DiscoveryRunError(f"{label}.limit is invalid")
        if channel == "reddit-oauth-search":
            if sort not in OAUTH_SORTS:
                raise DiscoveryRunError(f"{label}.sort is invalid for OAuth")
            if timeframe not in OAUTH_TIMEFRAMES:
                raise DiscoveryRunError(f"{label}.timeframe is invalid for OAuth")
        expected_authorization = (
            "reddit_bearer_token"
            if channel == "reddit-oauth-search"
            else "manual_receipt"
        )
        if entry.get("authorization") != expected_authorization:
            raise DiscoveryRunError(f"{label}.authorization is invalid")
    else:
        if channel != MANUAL_CHANNEL:
            raise DiscoveryRunError(f"{label}.channel must be manual-import")
        try:
            canonical_url = canonicalize_reddit_url(entry.get("url", ""))
        except (TypeError, ValueError) as exc:
            raise DiscoveryRunError(f"{label}.url is invalid") from exc
        if canonical_url != entry["url"]:
            raise DiscoveryRunError(f"{label}.url is not canonical")
        _required_string(entry.get("subreddit"), f"{label}.subreddit")
        for field in ("title", "original_query", "discovery_method", "source"):
            _required_string(entry.get(field), f"{label}.{field}", allow_empty=True)
    if entry.get("country") != plan["country"] or entry.get("locale") != plan["locale"]:
        raise DiscoveryRunError(f"{label}.locale does not match the plan")


def _validate_plan_shape(plan: Mapping[str, Any]) -> None:
    _require_exact_keys(plan, _PLAN_KEYS, "plan")
    if plan.get("schema_version") != SCHEMA_VERSION:
        raise DiscoveryRunError("plan schema_version is unsupported")
    if plan.get("stage") != "plan" or plan.get("state") != "planned":
        raise DiscoveryRunError("plan stage/state is invalid")
    try:
        _validate_batch_id(plan.get("batch_id"))
    except (TypeError, ValueError) as exc:
        raise DiscoveryRunError("plan batch_id is invalid") from exc
    _required_string(plan.get("country"), "plan.country")
    _required_string(plan.get("locale"), "plan.locale")
    _validate_timezone_string(plan.get("generated_at"), "plan.generated_at")
    for field in ("channels", "subreddits", "fixed_queries", "exclude_patterns"):
        value = plan.get(field)
        if not isinstance(value, list):
            raise DiscoveryRunError(f"plan.{field} must be a list")
        if not all(isinstance(item, str) and item.strip() for item in value):
            raise DiscoveryRunError(f"plan.{field} contains an invalid string")
    channels = plan["channels"]
    if not channels or len(set(channels)) != len(channels):
        raise DiscoveryRunError("plan.channels must be non-empty and unique")
    unknown_channels = sorted(set(channels) - set(SUPPORTED_CHANNELS))
    if unknown_channels:
        raise DiscoveryRunError(f"plan contains unknown channel: {unknown_channels[0]}")
    if len(set(plan["subreddits"])) != len(plan["subreddits"]):
        raise DiscoveryRunError("plan.subreddits must be unique")
    if not all(REDDIT_SUBREDDIT_PATTERN.fullmatch(item) for item in plan["subreddits"]):
        raise DiscoveryRunError("plan.subreddits contains an invalid Reddit name")
    for field in ("source_config_digest",):
        value = _required_string(plan.get(field), f"plan.{field}")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
            raise DiscoveryRunError(f"plan.{field} is invalid")
    _required_string(plan.get("source_config_digest_basis"), "plan.source_config_digest_basis")

    query_specs = plan.get("query_specs")
    manual_links = plan.get("manual_links")
    entries = plan.get("entries")
    if not isinstance(query_specs, list) or not isinstance(manual_links, list) or not isinstance(entries, list):
        raise DiscoveryRunError("plan query_specs/manual_links/entries must be lists")
    for index, entry in enumerate(query_specs, start=1):
        _validate_plan_entry(entry, label=f"plan.query_specs[{index}]", plan=plan, entry_type="query")
    for index, entry in enumerate(manual_links, start=1):
        _validate_plan_entry(entry, label=f"plan.manual_links[{index}]", plan=plan, entry_type="manual-link")
    if entries != [*query_specs, *manual_links]:
        raise DiscoveryRunError("plan.entries is not the controlled query/manual combination")
    query_ids = [entry["query_id"] for entry in entries]
    if len(query_ids) != len(set(query_ids)):
        raise DiscoveryRunError("plan query_id values must be unique")
    counts = plan.get("counts")
    if not isinstance(counts, dict):
        raise DiscoveryRunError("plan.counts must be an object")
    _require_exact_keys(counts, _PLAN_COUNTS_KEYS, "plan.counts")
    expected_counts = {
        "query_specs": len(query_specs),
        "manual_links": len(manual_links),
        "entries": len(entries),
    }
    if counts != expected_counts:
        raise DiscoveryRunError("plan.counts do not match plan entries")


def _validate_plan_manifest(manifest: Mapping[str, Any], plan: Mapping[str, Any]) -> None:
    _require_exact_keys(manifest, _PLAN_MANIFEST_KEYS, "plan manifest")
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise DiscoveryRunError("plan manifest schema_version is unsupported")
    for field in ("stage", "state", "batch_id", "plan_digest", "source_config_digest", "source_config_digest_basis", "counts", "channels"):
        if manifest.get(field) != plan.get(field):
            raise DiscoveryRunError(f"plan manifest {field} does not match plan")
    if manifest.get("waiting_for") is not None:
        raise DiscoveryRunError("plan manifest waiting_for must be null")
    for field in ("generated_at", "started_at", "finished_at"):
        if manifest.get(field) != plan["generated_at"]:
            raise DiscoveryRunError(f"plan manifest {field} does not match plan.generated_at")
    adapter_versions = manifest.get("adapter_versions")
    if adapter_versions != {"planner": SCHEMA_VERSION}:
        raise DiscoveryRunError("plan manifest adapter_versions are invalid")
    if manifest.get("files") != ["plan.json", "manifest.json"]:
        raise DiscoveryRunError("plan manifest files are invalid")
    limitations = manifest.get("limitations")
    if not isinstance(limitations, list) or not all(isinstance(item, str) and item.strip() for item in limitations):
        raise DiscoveryRunError("plan manifest limitations are invalid")
    artifacts = manifest.get("artifacts")
    output_artifacts = manifest.get("output_artifacts")
    if not isinstance(artifacts, dict) or not isinstance(output_artifacts, dict):
        raise DiscoveryRunError("plan manifest artifact records are missing")
    if set(artifacts) != {"plan.json"} or set(output_artifacts) != {"plan.json"}:
        raise DiscoveryRunError("plan manifest artifact records are invalid")


def _validate_plan_bundle(plan_dir: Path) -> _ValidatedPlan:
    if plan_dir.is_symlink() or not plan_dir.is_dir():
        raise DiscoveryRunError("plan-dir must be a regular directory")
    plan, plan_bytes = _load_json_object(plan_dir / "plan.json", "plan.json")
    manifest, manifest_bytes = _load_json_object(plan_dir / "manifest.json", "manifest.json")

    _validate_plan_shape(plan)
    plan_digest = plan.get("plan_digest")
    expected_plan_digest = _digest({key: value for key, value in plan.items() if key != "plan_digest"})
    if not isinstance(plan_digest, str) or plan_digest != expected_plan_digest:
        raise DiscoveryRunError("plan digest does not match plan bytes/content")
    manifest_digest = manifest.get("manifest_digest")
    expected_manifest_digest = _digest(
        {key: value for key, value in manifest.items() if key != "manifest_digest"}
    )
    if not isinstance(manifest_digest, str) or manifest_digest != expected_manifest_digest:
        raise DiscoveryRunError("manifest digest does not match manifest content")

    _validate_plan_manifest(manifest, plan)
    artifacts = manifest["artifacts"]
    output_artifacts = manifest["output_artifacts"]
    plan_artifact = _validate_artifact_descriptor(
        artifacts.get("plan.json"),
        expected_name="plan.json",
        actual_bytes=plan_bytes,
        label="plan",
    )
    output_plan_artifact = _validate_artifact_descriptor(
        output_artifacts.get("plan.json"),
        expected_name="plan.json",
        actual_bytes=plan_bytes,
        label="plan output",
    )
    if output_plan_artifact != plan_artifact:
        raise DiscoveryRunError("plan artifact records disagree")

    return _ValidatedPlan(
        plan=plan,
        plan_bytes=plan_bytes,
        manifest_artifact={
            "scope": "plan-dir",
            "mime": "application/json",
            "size": len(manifest_bytes),
            "sha256": _bytes_digest(manifest_bytes),
        },
    )


def _manual_input_rows(path: Path, batch_id: str) -> _ManualInput:
    if path.is_symlink() or not path.is_file():
        raise DiscoveryRunError("manual-input must be a regular CSV or JSON file")
    try:
        data = path.read_bytes()
        rows = ManualBatchAdapter().load(AdapterContext(path, batch_id, 0))
    except (AdapterError, OSError) as exc:
        raise DiscoveryRunError(str(exc)) from exc
    return _ManualInput(rows=rows, data=data, suffix=path.suffix.lower())


def _validate_row_types(row: Mapping[str, Any], label: str) -> None:
    for field in _STRING_FIELDS:
        if field in row and row[field] not in (None, "") and not isinstance(row[field], str):
            raise DiscoveryRunError(f"{label}.{field} must be a string")


def _row_value(row: Mapping[str, Any], field: str, default: str = "") -> str:
    value = row.get(field)
    if value in (None, ""):
        return default
    return value.strip() if isinstance(value, str) else default


def _manual_input_query_id(row: Mapping[str, Any]) -> str:
    subreddit = _row_value(row, "subreddit").removeprefix("r/").casefold()
    context = {
        "channel": MANUAL_CHANNEL,
        "original_query": _row_value(row, "original_query"),
        "discovery_method": _row_value(row, "discovery_method"),
        "subreddit": subreddit,
    }
    expected = f"q_{_digest(context).removeprefix('sha256:')}"
    supplied = row.get("query_id")
    if supplied in (None, ""):
        return expected
    if not isinstance(supplied, str) or not supplied.strip():
        raise DiscoveryRunError("manual input query_id must be a non-empty string")
    if supplied.strip() != expected:
        raise DiscoveryRunError("manual input query_id does not match canonical lineage")
    return expected


def _prepare_plan_link(link: Mapping[str, Any], batch_id: str, generated_at: str) -> dict[str, Any]:
    row = dict(link)
    row.update(
        {
            "batch_id": batch_id,
            "collected_at": generated_at,
            "review_status": "pending",
            "access_status": "unknown",
            "channel": MANUAL_CHANNEL,
            "source": _row_value(link, "source", "manual-link"),
            "discovery_method": _row_value(link, "discovery_method", "manual-link"),
        }
    )
    return row


def _prepare_manual_input(row: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    if not isinstance(row, dict):
        raise DiscoveryRunError("manual input candidate row must be an object")
    _validate_row_types(row, "manual input row")
    prepared = dict(row)
    prepared["channel"] = _row_value(row, "channel", MANUAL_CHANNEL)
    if prepared["channel"] != MANUAL_CHANNEL:
        raise DiscoveryRunError("manual input channel must be manual-import")
    prepared["source"] = _row_value(row, "source", "manual-input")
    prepared["discovery_method"] = _row_value(row, "discovery_method", "manual-input")
    prepared["review_status"] = "pending"
    prepared["access_status"] = "unknown"
    query_id = _manual_input_query_id(prepared)
    prepared["query_id"] = query_id
    return prepared, query_id


def _prepare_oauth_result(
    result: Mapping[str, Any] | CandidatePost,
    *,
    query_spec: Mapping[str, Any],
    batch_id: str,
    adapter_query: str,
    collected_at: str,
) -> dict[str, Any]:
    if isinstance(result, CandidatePost):
        row = result.as_dict()
    elif isinstance(result, Mapping):
        row = dict(result)
    else:
        raise DiscoveryRunError("OAuth adapter returned a non-object record")
    _validate_row_types(row, "OAuth adapter result")
    for field in ("title", "url", "subreddit"):
        value = row.get(field)
        if not isinstance(value, str) or not value.strip():
            raise DiscoveryRunError(f"OAuth adapter result missing {field}")
    try:
        canonical_url = canonicalize_reddit_url(row["url"])
    except (TypeError, ValueError) as exc:
        raise DiscoveryRunError("OAuth adapter result url is not a Reddit thread URL") from exc
    if row["subreddit"].strip().removeprefix("r/").casefold() != query_spec["subreddit"].casefold():
        raise DiscoveryRunError("OAuth adapter result subreddit does not match QuerySpec")
    for field in ("score", "comments"):
        value = row.get(field)
        if value not in (None, "") and (isinstance(value, bool) or not isinstance(value, int)):
            raise DiscoveryRunError(f"OAuth adapter result {field} must be an integer or null")
    if row.get("created_at") not in (None, "") and not isinstance(row.get("created_at"), str):
        raise DiscoveryRunError("OAuth adapter result created_at must be a string or null")
    prepared = dict(row)
    prepared.update(
        {
            "query_id": query_spec["query_id"],
            "channel": "reddit-oauth-search",
            "source": _row_value(row, "source", "reddit-oauth-search"),
            "original_query": query_spec["query"],
            "discovery_method": "reddit-oauth-search",
            "batch_id": batch_id,
            "collected_at": _row_value(row, "collected_at", collected_at),
            "review_status": "pending",
            "access_status": "unknown",
            "text": "",
            "url": canonical_url,
            "subreddit": row["subreddit"].strip().removeprefix("r/"),
            "adapter_query": adapter_query,
        }
    )
    return prepared


def _waiting_oauth_receipt(query_spec: Mapping[str, Any]) -> dict[str, Any]:
    adapter_query = adapter_query_for(query_spec["query"], query_spec["subreddit"])
    return {
        "query_id": query_spec["query_id"],
        "channel": "reddit-oauth-search",
        "subreddit": query_spec["subreddit"],
        "original_query": query_spec["query"],
        "adapter_query": adapter_query,
        "sort": query_spec["sort"],
        "timeframe": query_spec["timeframe"],
        "requested_limit": query_spec["limit"],
        "effective_limit": None,
        "authorization": query_spec["authorization"],
        "executed": False,
        "status": "waiting_for_source_credentials",
        "started_at": None,
        "completed_at": None,
        "started_count": 0,
        "completed_count": 0,
        "empty_count": 0,
        "failed_count": 0,
        "result_count": 0,
        "candidate_contribution_count": 0,
        "accepted_count": 0,
    }


def _run_oauth_queries(
    query_specs: list[Mapping[str, Any]],
    *,
    batch_id: str,
    adapter: OAuthDiscoveryAdapter,
    bearer_token: str,
) -> tuple[list[_SourceRecord], list[dict[str, Any]]]:
    records: list[_SourceRecord] = []
    receipts: list[dict[str, Any]] = []
    for query_index, query_spec in enumerate(query_specs, start=1):
        started_at = utc_now_iso()
        try:
            validate_oauth_query_spec(query_spec)
            adapter_query = adapter_query_for(query_spec["query"], query_spec["subreddit"])
            results = list(adapter.discover(query_spec, bearer_token))
            prepared_results = [
                _prepare_oauth_result(
                    result,
                    query_spec=query_spec,
                    batch_id=batch_id,
                    adapter_query=adapter_query,
                    collected_at=started_at,
                )
                for result in results
            ]
        except Exception as exc:
            raise DiscoveryRunError(
                f"OAuth query {query_spec['query_id']} failed closed: {type(exc).__name__}"
            ) from None
        completed_at = utc_now_iso()
        receipts.append(
            {
                "query_id": query_spec["query_id"],
                "channel": "reddit-oauth-search",
                "subreddit": query_spec["subreddit"],
                "original_query": query_spec["query"],
                "adapter_query": adapter_query,
                "sort": query_spec["sort"],
                "timeframe": query_spec["timeframe"],
                "requested_limit": query_spec["limit"],
                "effective_limit": query_spec["limit"],
                "authorization": query_spec["authorization"],
                "executed": True,
                "status": "completed_empty" if not prepared_results else "completed",
                "started_at": started_at,
                "completed_at": completed_at,
                "started_count": 1,
                "completed_count": 1,
                "empty_count": int(not prepared_results),
                "failed_count": 0,
                "result_count": len(prepared_results),
                "candidate_contribution_count": 0,
                "accepted_count": 0,
            }
        )
        for result_index, prepared in enumerate(prepared_results, start=1):
            records.append(
                _SourceRecord(
                    source_record_id=f"oauth-{query_index:03d}-{result_index:03d}",
                    origin="oauth_search",
                    query_id=query_spec["query_id"],
                    row=prepared,
                )
            )
    return records, receipts


def _finalize_oauth_receipts(
    receipts: list[dict[str, Any]],
    valid: Iterable[tuple[_SourceRecord, CandidatePost]],
    accepted_candidate_ids: set[int],
) -> None:
    """Attach post-filter contribution counts without changing raw result counts."""
    valid_records = tuple(valid)
    for receipt in receipts:
        query_id = receipt["query_id"]
        contribution_count = sum(
            id(candidate) in accepted_candidate_ids
            for record, candidate in valid_records
            if record.origin == "oauth_search" and record.query_id == query_id
        )
        receipt["candidate_contribution_count"] = contribution_count
        receipt["accepted_count"] = contribution_count


def _required_next_steps(
    *,
    credentials_status: str,
    pending_channels: Iterable[str],
    manual_input_obligation: bool,
    expand_query_plan_obligation: bool,
    accepted_count: int,
) -> list[str]:
    """Derive all outstanding obligations in the fixed operator-facing order."""
    obligations = {
        "source_credentials": credentials_status == "missing",
        "source_receipt": bool(tuple(pending_channels)),
        "manual_input": manual_input_obligation,
        "expand_query_plan": expand_query_plan_obligation,
        "page_review": accepted_count > 0,
    }
    steps = [
        step
        for step in (
            "source_credentials",
            "source_receipt",
            "manual_input",
            "expand_query_plan",
            "page_review",
        )
        if obligations[step]
    ]
    if not steps:
        raise DiscoveryRunError("discovery ended without a required waiting obligation")
    return steps


def _source_record_fields(record: _SourceRecord, candidate: CandidatePost | None = None) -> dict[str, Any]:
    row = record.row
    raw_url = row.get("url") or row.get("canonical_url")
    result: dict[str, Any] = {
        "source_record_id": record.source_record_id,
        "origin": record.origin,
        "query_id": record.query_id,
        "channel": _row_value(row, "channel"),
        "source": _row_value(row, "source"),
        "original_query": _row_value(row, "original_query"),
        "discovery_method": _row_value(row, "discovery_method"),
        "adapter_query": _row_value(row, "adapter_query"),
        "batch_id": _row_value(row, "batch_id"),
        "url": raw_url if isinstance(raw_url, str) else None,
    }
    if isinstance(raw_url, str) and raw_url:
        try:
            result["canonical_url"] = canonicalize_reddit_url(raw_url)
        except ValueError:
            pass
    if candidate is not None:
        result.update(
            {
                "url": candidate.url,
                "canonical_url": candidate.url,
                "candidate_id": candidate.candidate_id,
                "title": candidate.title,
                "text": candidate.text,
                "review_status": candidate.review_status,
                "access_status": candidate.access_status,
            }
        )
    else:
        for field in ("title", "text", "review_status", "access_status"):
            value = row.get(field)
            if isinstance(value, str) and len(value) <= 500:
                result[field] = value
    return result


def _matched_exclude(candidate: CandidatePost, patterns: Iterable[str]) -> str | None:
    haystack = f"{candidate.title}\n{candidate.text}".lower()
    return next(
        (
            pattern.strip()
            for pattern in patterns
            if pattern.strip() and pattern.strip().lower() in haystack
        ),
        None,
    )


def _jsonl_bytes(records: Iterable[Mapping[str, Any]]) -> bytes:
    return b"".join(
        (json.dumps(dict(record), ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode(
            "utf-8"
        )
        for record in records
    )


def _artifact(path: str, data: bytes, mime: str) -> dict[str, Any]:
    return {"path": path, "mime": mime, "size": len(data), "sha256": _bytes_digest(data)}


def _build_stage_manifest(
    validated: _ValidatedPlan,
    *,
    counts: dict[str, int],
    channels: list[dict[str, Any]],
    query_receipts: list[dict[str, Any]],
    credentials_status: str,
    manual_input: _ManualInput | None,
    state: str,
    waiting_for: str,
    required_next_steps: list[str],
    generated_at: str,
    raw_bytes: bytes,
    candidate_bytes: bytes,
) -> dict[str, Any]:
    plan = validated.plan
    raw_artifact = _artifact("raw-discovery.jsonl", raw_bytes, "application/jsonl")
    candidate_artifact = _artifact("candidates.json", candidate_bytes, "application/json")
    manifest: dict[str, Any] = {
        "schema_version": RUN_SCHEMA_VERSION,
        "batch_id": plan["batch_id"],
        "stage": "discover",
        "state": state,
        "waiting_for": waiting_for,
        "country": plan["country"],
        "locale": plan["locale"],
        "generated_at": generated_at,
        "started_at": generated_at,
        "finished_at": generated_at,
        "plan_digest": plan["plan_digest"],
        "source_config_digest": plan.get("source_config_digest"),
        "exclude_patterns": list(plan.get("exclude_patterns", [])),
        "public_query_specs": [
            public_query_projection(query_spec)
            for query_spec in plan.get("query_specs", [])
            if query_spec.get("channel") == "public-web-search-receipt"
        ],
        "input_artifacts": {
            "plan.json": {
                "scope": "validated plan directory",
                "mime": "application/json",
                "size": len(validated.plan_bytes),
                "sha256": _bytes_digest(validated.plan_bytes),
            },
            "manifest.json": validated.manifest_artifact,
        },
        "adapter_versions": {"runner": RUN_SCHEMA_VERSION},
        "query_receipts": query_receipts,
        "credentials": {"status": credentials_status, "source": "environment"},
        "channels": channels,
        "pending_channels": [
            item["channel"] for item in channels if item["status"] == "pending"
        ],
        "counts": counts,
        "artifacts": {
            "raw-discovery.jsonl": raw_artifact,
            "candidates.json": candidate_artifact,
        },
        "output_artifacts": {
            "raw-discovery.jsonl": raw_artifact,
            "candidates.json": candidate_artifact,
        },
        "files": ["raw-discovery.jsonl", "candidates.json", "stage-manifest.json"],
        "required_next_steps": required_next_steps,
        "limitations": [
            "page review was not executed; candidates remain at the next review boundary",
            "unsupported plan channels are pending and were not marked completed",
        ],
    }
    if any(item["channel"] == MANUAL_CHANNEL for item in channels):
        manifest["adapter_versions"][MANUAL_CHANNEL] = "ManualBatchAdapter/v1"
    if any(item["channel"] == "reddit-oauth-search" for item in channels):
        manifest["adapter_versions"]["reddit-oauth-search"] = "RedditOAuthDiscoveryAdapter/v1"
        manifest["limitations"].insert(
            0,
            "OAuth discovery used the approved Reddit API path only when source credentials were available",
        )
    else:
        manifest["limitations"].insert(0, "no network request was made")
    if credentials_status == "missing":
        manifest["limitations"].insert(
            1,
            "REDDIT_BEARER_TOKEN was unavailable; the OAuth adapter was not called",
        )
    if query_receipts and all(item["status"] == "completed_empty" for item in query_receipts):
        manifest["limitations"].append(
            "executed OAuth queries returned no records; expand the query plan before continuing",
        )
    elif query_receipts and all(
        item.get("executed") and item.get("candidate_contribution_count") == 0
        for item in query_receipts
    ):
        manifest["limitations"].append(
            "executed OAuth queries produced no usable unique candidates after filtering; "
            "expand the query plan before continuing",
        )
    if manual_input is not None:
        manifest["input_artifacts"]["manual-input"] = {
            "scope": "typed --manual-input source",
            "format": manual_input.suffix.lstrip("."),
            "size": len(manual_input.data),
            "sha256": _bytes_digest(manual_input.data),
        }
    manifest["manifest_digest"] = _digest(manifest)
    return manifest


def _publish(
    output_dir: Path,
    *,
    raw_bytes: bytes,
    candidate_bytes: bytes,
    manifest: dict[str, Any],
    template_bytes: bytes | None = None,
    receipt_bytes: bytes | None = None,
    page_review_template_bytes: bytes | None = None,
    keyword_cluster_template_bytes: bytes | None = None,
    page_review_receipt_bytes: bytes | None = None,
    keyword_cluster_receipt_bytes: bytes | None = None,
    keyword_clusters_bytes: bytes | None = None,
    market_gate_rules_receipt_bytes: bytes | None = None,
    market_evidence_keyword_stage_archive_bytes: bytes | None = None,
    market_evidence_template_bytes: bytes | None = None,
    market_evidence_receipt_bytes: bytes | None = None,
    market_gate_bytes: bytes | None = None,
    market_evidence_rules_stage_archive_bytes: bytes | None = None,
) -> None:
    try:
        target, parent = _validate_output_path(output_dir)
    except DiscoveryPlanError as exc:
        raise DiscoveryRunError(str(exc)) from exc
    try:
        parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(parent)))
    except OSError as exc:
        raise DiscoveryRunError("could not create discovery run staging directory") from exc
    try:
        (staging / "raw-discovery.jsonl").write_bytes(raw_bytes)
        (staging / "candidates.json").write_bytes(candidate_bytes)
        if template_bytes is not None:
            (staging / "public-web-search-template.json").write_bytes(template_bytes)
        if receipt_bytes is not None:
            (staging / PUBLIC_RECEIPT_NAME).write_bytes(receipt_bytes)
        if page_review_receipt_bytes is not None:
            (staging / "page-review-receipt.json").write_bytes(page_review_receipt_bytes)
        if page_review_template_bytes is not None:
            (staging / "page-review-template.json").write_bytes(page_review_template_bytes)
        if keyword_cluster_template_bytes is not None:
            (staging / "keyword-cluster-template.json").write_bytes(keyword_cluster_template_bytes)
        if keyword_cluster_receipt_bytes is not None:
            (staging / "keyword-cluster-receipt.json").write_bytes(keyword_cluster_receipt_bytes)
        if keyword_clusters_bytes is not None:
            (staging / "keyword-clusters.json").write_bytes(keyword_clusters_bytes)
        if market_gate_rules_receipt_bytes is not None:
            (staging / "market-gate-rules-receipt.json").write_bytes(market_gate_rules_receipt_bytes)
        if market_evidence_keyword_stage_archive_bytes is not None:
            (staging / "market-evidence-template.keyword-stage.json").write_bytes(
                market_evidence_keyword_stage_archive_bytes
            )
        if market_evidence_template_bytes is not None:
            (staging / "market-evidence-template.json").write_bytes(market_evidence_template_bytes)
        if market_evidence_receipt_bytes is not None:
            (staging / "market-evidence-receipt.json").write_bytes(market_evidence_receipt_bytes)
        if market_gate_bytes is not None:
            (staging / "market-gate.json").write_bytes(market_gate_bytes)
        if market_evidence_rules_stage_archive_bytes is not None:
            (staging / "market-evidence-template.rules-stage.json").write_bytes(
                market_evidence_rules_stage_archive_bytes
            )
        (staging / "stage-manifest.json").write_bytes(
            (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        )
        try:
            _publish_staging_directory(staging, target)
        except DiscoveryPlanError as exc:
            raise DiscoveryRunError(str(exc)) from exc
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def run_discovery(
    plan_dir: Path,
    output_dir: Path,
    *,
    manual_input: Path | None = None,
    oauth_adapter: OAuthDiscoveryAdapter | None = None,
) -> DiscoveryRunResult:
    """Run planned manual and Reddit OAuth discovery and publish a waiting checkpoint."""
    validated = _validate_plan_bundle(Path(plan_dir))
    plan = validated.plan
    channels = plan["channels"]
    if manual_input is not None and MANUAL_CHANNEL not in channels:
        raise DiscoveryRunError("manual-input requires manual-import to be enabled in the plan")

    generated_at = utc_now_iso()
    manual_links = plan["manual_links"] if MANUAL_CHANNEL in channels else []
    manual_input_result = (
        _manual_input_rows(Path(manual_input), plan["batch_id"]) if manual_input else None
    )
    input_rows = manual_input_result.rows if manual_input_result is not None else []
    records: list[_SourceRecord] = []
    for index, link in enumerate(manual_links, start=1):
        records.append(
            _SourceRecord(
                source_record_id=f"plan-manual-link-{index:03d}",
                origin="plan.manual_link",
                query_id=link["query_id"],
                row=_prepare_plan_link(link, plan["batch_id"], generated_at),
            )
        )
    for index, input_row in enumerate(input_rows, start=1):
        prepared, query_id = _prepare_manual_input(input_row)
        records.append(
            _SourceRecord(
                source_record_id=f"manual-input-{index:03d}",
                origin="manual_input",
                query_id=query_id,
                row=prepared,
            )
        )
    manual_record_count = len(records)

    oauth_query_specs = [
        query_spec
        for query_spec in plan["query_specs"]
        if query_spec["channel"] == "reddit-oauth-search"
    ]
    oauth_records: list[_SourceRecord] = []
    query_receipts: list[dict[str, Any]] = []
    credentials_status = "not_required"
    if oauth_query_specs:
        try:
            bearer_token = require_bearer_token()
        except RedditApiConfigError:
            credentials_status = "missing"
            try:
                query_receipts = [
                    _waiting_oauth_receipt(query_spec)
                    for query_spec in oauth_query_specs
                ]
            except Exception as exc:
                raise DiscoveryRunError(
                    f"OAuth credential checkpoint failed closed: {type(exc).__name__}"
                ) from None
        else:
            credentials_status = "available"
            oauth_records, query_receipts = _run_oauth_queries(
                oauth_query_specs,
                batch_id=plan["batch_id"],
                adapter=oauth_adapter or RedditOAuthDiscoveryAdapter(),
                bearer_token=bearer_token,
            )
    records.extend(oauth_records)

    raw_records: list[dict[str, Any]] = []
    valid: list[tuple[_SourceRecord, CandidatePost]] = []
    for record in records:
        try:
            candidate = normalize_row(
                record.row,
                batch_id=plan["batch_id"],
                default_channel=MANUAL_CHANNEL,
                default_source=record.origin,
            )
            if not candidate.provenance_complete:
                raise DiscoveryRunError("incomplete provenance")
        except (DiscoveryRunError, TypeError, ValueError) as exc:
            raw = _source_record_fields(record)
            raw["batch_id"] = plan["batch_id"]
            raw["status"] = "invalid"
            raw["reason"] = str(exc)
            raw_records.append(raw)
            continue
        valid.append((record, candidate))

    filtered = dedupe_and_exclude(
        [candidate for _, candidate in valid],
        exclude_patterns=plan["exclude_patterns"],
    )
    accepted_by_url = {candidate.url: candidate for candidate in filtered.candidates}
    accepted_candidate_ids = {id(candidate) for candidate in filtered.candidates}
    manual_accepted_count = sum(
        id(candidate) in accepted_candidate_ids
        for record, candidate in valid
        if record.origin in {"plan.manual_link", "manual_input"}
    )
    _finalize_oauth_receipts(query_receipts, valid, accepted_candidate_ids)
    primary_by_url: dict[str, _SourceRecord] = {}
    for record, candidate in valid:
        if id(candidate) in accepted_candidate_ids and candidate.url not in primary_by_url:
            primary_by_url[candidate.url] = record

    refs_by_url: dict[str, list[dict[str, Any]]] = {}
    for record, candidate in valid:
        refs_by_url.setdefault(candidate.url, []).append(
            {
                "source_record_id": record.source_record_id,
                "origin": record.origin,
                "query_id": record.query_id,
                "channel": _row_value(record.row, "channel"),
                "source": _row_value(record.row, "source"),
                "original_query": _row_value(record.row, "original_query"),
                "discovery_method": _row_value(record.row, "discovery_method"),
                "adapter_query": _row_value(record.row, "adapter_query"),
                "batch_id": plan["batch_id"],
            }
        )

    for record, candidate in valid:
        raw = _source_record_fields(record, candidate)
        raw["batch_id"] = plan["batch_id"]
        if id(candidate) in accepted_candidate_ids:
            status = "accepted" if primary_by_url[candidate.url] is record else "duplicate"
            raw["status"] = status
            if status == "duplicate":
                raw["reason"] = "duplicate canonical URL"
        elif (matched_pattern := _matched_exclude(candidate, plan["exclude_patterns"])):
            raw["status"] = "excluded"
            raw["reason"] = f"exclude_pattern:{matched_pattern}"
        else:
            raw["status"] = "duplicate"
            raw["reason"] = "duplicate canonical URL"
        raw_records.append(raw)

    raw_records.sort(key=lambda record: record["source_record_id"])
    candidate_items: list[dict[str, Any]] = []
    for url in sorted(accepted_by_url):
        candidate = accepted_by_url[url]
        primary = primary_by_url[url]
        item = candidate.as_dict()
        item["canonical_url"] = candidate.url
        item["query_id"] = primary.query_id
        item["source_record_id"] = primary.source_record_id
        item["discovery_refs"] = refs_by_url[url]
        item["adapter_query"] = _row_value(primary.row, "adapter_query")
        candidate_items.append(item)

    invalid_count = sum(record["status"] == "invalid" for record in raw_records)
    duplicate_count = sum(record["status"] == "duplicate" for record in raw_records)
    excluded_count = sum(record["status"] == "excluded" for record in raw_records)
    accepted_count = len(candidate_items)
    counts = {
        "input_count": len(records),
        "accepted_count": accepted_count,
        "candidate_count": accepted_count,
        "duplicate_count": duplicate_count,
        "excluded_count": excluded_count,
        "invalid_count": invalid_count,
    }

    manual_invalid_count = sum(
        record["status"] == "invalid"
        and record["origin"] in {"plan.manual_link", "manual_input"}
        for record in raw_records
    )
    manual_input_obligation = MANUAL_CHANNEL in channels and (
        manual_record_count == 0
        or manual_invalid_count > 0
        or manual_accepted_count == 0
    )
    oauth_result_count = sum(item["result_count"] for item in query_receipts)
    oauth_contribution_count = sum(
        item["candidate_contribution_count"] for item in query_receipts
    )
    oauth_no_usable_candidates = bool(query_receipts) and credentials_status == "available" and (
        accepted_count == 0
        and all(
            item["executed"] and item["status"] in {"completed", "completed_empty"}
            for item in query_receipts
        )
    )
    channel_status: list[dict[str, Any]] = []
    for channel in channels:
        if channel == MANUAL_CHANNEL:
            if not manual_input_obligation and manual_accepted_count:
                status = "completed"
                waiting = "page_review"
                reason = "manual records were imported; page review remains required"
            else:
                status = "waiting"
                waiting = "manual_input"
                reason = "manual input is required before a candidate can reach page review"
            channel_status.append(
                {
                    "channel": channel,
                    "status": status,
                    "waiting_for": waiting,
                    "reason": reason,
                    "executed": manual_record_count > 0,
                    "result_count": manual_record_count,
                    "candidate_contribution_count": manual_accepted_count,
                    "accepted_count": manual_accepted_count,
                }
            )
        elif channel == "reddit-oauth-search":
            if credentials_status == "missing":
                channel_status.append(
                    {
                        "channel": channel,
                        "status": "waiting",
                        "waiting_for": "source_credentials",
                        "reason": "REDDIT_BEARER_TOKEN is unavailable; OAuth queries were not called",
                        "executed": False,
                        "result_count": 0,
                        "candidate_contribution_count": 0,
                        "accepted_count": 0,
                    }
                )
            elif oauth_query_specs:
                all_empty = all(
                    item["result_count"] == 0 for item in query_receipts
                )
                channel_status.append(
                    {
                        "channel": channel,
                        "status": "completed_empty" if all_empty else "completed",
                        "waiting_for": (
                            "expand_query_plan"
                            if oauth_no_usable_candidates
                            else "page_review"
                        ),
                        "reason": (
                            "all OAuth queries returned no records"
                            if all_empty
                            and oauth_no_usable_candidates
                            else "OAuth queries returned no usable unique candidates; expand the query plan"
                            if oauth_no_usable_candidates
                            else "OAuth queries completed; page review remains required"
                        ),
                        "executed": True,
                        "result_count": oauth_result_count,
                        "candidate_contribution_count": oauth_contribution_count,
                        "accepted_count": oauth_contribution_count,
                    }
                )
            else:
                channel_status.append(
                    {
                        "channel": channel,
                        "status": "pending",
                        "waiting_for": "source_receipt",
                        "reason": "OAuth channel has no QuerySpec to execute",
                        "executed": False,
                        "result_count": 0,
                        "candidate_contribution_count": 0,
                        "accepted_count": 0,
                    }
                )
        else:
            channel_status.append(
                {
                    "channel": channel,
                    "status": "pending",
                    "waiting_for": "source_receipt",
                    "reason": "adapter is not implemented in P0-2a",
                    "executed": False,
                    "result_count": 0,
                    "candidate_contribution_count": 0,
                    "accepted_count": 0,
                }
            )

    pending_channels = [
        item["channel"] for item in channel_status if item["status"] == "pending"
    ]
    expand_query_plan_obligation = oauth_no_usable_candidates
    required_next_steps = _required_next_steps(
        credentials_status=credentials_status,
        pending_channels=pending_channels,
        manual_input_obligation=manual_input_obligation,
        expand_query_plan_obligation=expand_query_plan_obligation,
        accepted_count=accepted_count,
    )
    waiting_for = required_next_steps[0]
    state = f"waiting_for_{waiting_for}"

    raw_bytes = _jsonl_bytes(raw_records)
    candidate_bytes = (
        json.dumps(candidate_items, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    stage_manifest = _build_stage_manifest(
        validated,
        counts=counts,
        channels=channel_status,
        query_receipts=query_receipts,
        credentials_status=credentials_status,
        manual_input=manual_input_result,
        state=state,
        waiting_for=waiting_for,
        required_next_steps=required_next_steps,
        generated_at=generated_at,
        raw_bytes=raw_bytes,
        candidate_bytes=candidate_bytes,
    )
    template_bytes = attach_public_web_search_template(plan, stage_manifest)
    page_review_template_bytes = None
    if stage_manifest["required_next_steps"] == ["page_review"]:
        from .page_review import attach_page_review_template

        page_review_template_bytes = attach_page_review_template(stage_manifest, candidate_items)
    _publish(
        Path(output_dir),
        raw_bytes=raw_bytes,
        candidate_bytes=candidate_bytes,
        manifest=stage_manifest,
        template_bytes=template_bytes,
        page_review_template_bytes=page_review_template_bytes,
    )
    return DiscoveryRunResult(output_dir=Path(output_dir), stage_manifest=stage_manifest)
