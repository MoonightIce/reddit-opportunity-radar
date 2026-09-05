"""Controlled page-review receipt boundary for discovery stages.

This module deliberately does not interpret a Reddit page or infer keyword
meaning.  It only binds a human receipt to the exact candidate projection
that a discovery stage published.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .candidate_identity import CANDIDATE_ID_ALGORITHM, candidate_id_for_url
from .canonicalization import canonicalize_reddit_url, is_reddit_thread_url
from .discovery_plan import _bytes_digest, _digest
from .discovery_run import (
    DiscoveryRunError,
    DiscoveryRunResult,
    _artifact,
    _publish,
    _validate_timezone_string,
)
from .discovery_public import PUBLIC_RECEIPT_NAME
from .models import CandidatePost


PAGE_TEMPLATE_NAME = "page-review-template.json"
PAGE_RECEIPT_NAME = "page-review-receipt.json"
PAGE_TEMPLATE_SCHEMA = "page_review_template_v1"
PAGE_RECEIPT_SCHEMA = "page_review_receipt_v1"
KEYWORD_CLUSTER_TEMPLATE_NAME = "keyword-cluster-template.json"
KEYWORD_CLUSTER_TEMPLATE_SCHEMA = "keyword_cluster_template_v1"
KEYWORD_CLUSTER_ID_ALGORITHM = (
    "kwc_<sha256(country + NUL + locale + NUL + normalized primary_keyword UTF-8 bytes)>"
)
PAGE_PROJECTION_SCHEMA = "page_review_prior_stage_projection_v1"
PAGE_PROJECTION_BASIS = (
    "sha256 of canonical stage-manifest JSON after removing manifest_digest, "
    "page_review_template_binding, the page-review template artifact descriptors, "
    "and the page-review template file entry"
)
KEYWORD_PROJECTION_BASIS = (
    "sha256 of canonical page-review stage-manifest JSON after removing manifest_digest, "
    "page_review_template_binding, keyword_cluster_template_binding, the keyword-cluster "
    "template artifact descriptors, and the keyword-cluster template file entry"
)


class PageReviewError(DiscoveryRunError):
    """Raised when a page-review template or receipt cannot be verified."""


class _DuplicateJSONKey(ValueError):
    """Raised when a page-review artifact contains an ambiguous JSON object."""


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
class _PagePrior:
    run_dir: Path
    manifest: dict[str, Any]
    manifest_bytes: bytes
    raw_bytes: bytes
    raw_records: list[dict[str, Any]]
    candidate_bytes: bytes
    candidate_items: list[dict[str, Any]]
    candidates: list[CandidatePost]
    template: dict[str, Any]
    template_bytes: bytes
    template_artifact: dict[str, Any]
    public_receipt_bytes: bytes | None
    public_receipt_artifact: dict[str, Any] | None


def _pretty_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _read_regular(path: Path, label: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise PageReviewError(f"{label} must be a regular file")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise PageReviewError(f"could not read {label}") from exc


def _read_json(path: Path, label: str) -> tuple[Any, bytes]:
    data = _read_regular(path, label)
    try:
        value = _strict_json_loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, _DuplicateJSONKey) as exc:
        raise PageReviewError(f"{label} is not valid JSON") from exc
    return value, data


def _require_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PageReviewError(f"{label} must be a non-empty string")
    return value.strip()


def _descriptor(descriptor: Any, *, name: str, data: bytes, label: str, mime: str = "application/json") -> None:
    if not isinstance(descriptor, dict):
        raise PageReviewError(f"{label} descriptor is missing")
    if descriptor.get("path") != name or descriptor.get("mime") != mime:
        raise PageReviewError(f"{label} descriptor is invalid")
    if descriptor.get("size") != len(data) or descriptor.get("sha256") != _bytes_digest(data):
        raise PageReviewError(f"{label} descriptor does not match bytes")


def page_stage_projection(manifest: Mapping[str, Any]) -> dict[str, Any]:
    projection = copy.deepcopy(dict(manifest))
    projection.pop("manifest_digest", None)
    projection.pop("page_review_template_binding", None)
    for field in ("artifacts", "output_artifacts"):
        descriptors = projection.get(field)
        if isinstance(descriptors, dict):
            descriptors.pop(PAGE_TEMPLATE_NAME, None)
    files = projection.get("files")
    if isinstance(files, list):
        projection["files"] = [name for name in files if name != PAGE_TEMPLATE_NAME]
    return projection


def page_stage_projection_digest(manifest: Mapping[str, Any]) -> str:
    return _digest(page_stage_projection(manifest))


def keyword_cluster_projection_digest(manifest: Mapping[str, Any]) -> str:
    projection = copy.deepcopy(dict(manifest))
    projection.pop("manifest_digest", None)
    projection.pop("page_review_template_binding", None)
    projection.pop("keyword_cluster_template_binding", None)
    for field in ("artifacts", "output_artifacts"):
        descriptors = projection.get(field)
        if isinstance(descriptors, dict):
            descriptors.pop(KEYWORD_CLUSTER_TEMPLATE_NAME, None)
    files = projection.get("files")
    if isinstance(files, list):
        projection["files"] = [name for name in files if name != KEYWORD_CLUSTER_TEMPLATE_NAME]
    return _digest(projection)


def _candidate_template_item(item: Mapping[str, Any]) -> dict[str, Any]:
    url = item.get("url") or item.get("canonical_url")
    if not isinstance(url, str) or not url:
        raise PageReviewError("candidate is missing a URL")
    try:
        canonical = canonicalize_reddit_url(url)
    except ValueError as exc:
        raise PageReviewError("candidate URL is invalid") from exc
    candidate_id = item.get("candidate_id")
    expected = candidate_id_for_url(canonical)
    if candidate_id != expected:
        raise PageReviewError("candidate_id does not match the canonical Reddit URL")
    return {
        "candidate_id": expected,
        "title": _require_string(item.get("title"), "candidate.title"),
        "canonical_url": canonical,
        "subreddit": _require_string(item.get("subreddit"), "candidate.subreddit"),
    }


def attach_page_review_template(
    manifest: dict[str, Any], candidate_items: list[dict[str, Any]]
) -> bytes:
    """Attach a page-review template only at the exact page-review boundary."""
    if manifest.get("required_next_steps") != ["page_review"]:
        raise PageReviewError("page-review template is only valid at the page_review boundary")
    if not candidate_items:
        raise PageReviewError("page-review template requires at least one candidate")
    candidates = sorted(
        (_candidate_template_item(item) for item in candidate_items),
        key=lambda item: item["candidate_id"],
    )
    ids = [item["candidate_id"] for item in candidates]
    if len(ids) != len(set(ids)):
        raise PageReviewError("page-review template contains duplicate candidate_id")
    projection_digest = page_stage_projection_digest(manifest)
    template = {
        "schema_version": PAGE_TEMPLATE_SCHEMA,
        "receipt_kind": "page-review",
        "batch_id": manifest["batch_id"],
        "plan_digest": manifest["plan_digest"],
        "prior_stage_projection_digest": projection_digest,
        "prior_stage_projection_digest_basis": PAGE_PROJECTION_BASIS,
        "candidate_id_algorithm": CANDIDATE_ID_ALGORITHM,
        "country": _require_string(manifest.get("country"), "stage-manifest.country"),
        "locale": _require_string(manifest.get("locale"), "stage-manifest.locale"),
        "candidates": candidates,
        "instructions": (
            "Open each canonical Reddit thread and provide only the receipt fields. "
            "The CLI does not infer relevance, keywords, intent, or pain statements."
        ),
    }
    template_bytes = _pretty_json(template)
    artifact = _artifact(PAGE_TEMPLATE_NAME, template_bytes, "application/json")
    manifest.setdefault("artifacts", {})[PAGE_TEMPLATE_NAME] = artifact
    manifest.setdefault("output_artifacts", {})[PAGE_TEMPLATE_NAME] = artifact
    files = [name for name in manifest.get("files", []) if name not in {PAGE_TEMPLATE_NAME, "stage-manifest.json"}]
    manifest["files"] = [*files, PAGE_TEMPLATE_NAME, "stage-manifest.json"]
    manifest["page_review_template_binding"] = {
        "schema_version": PAGE_PROJECTION_SCHEMA,
        "sha256": projection_digest,
        "basis": PAGE_PROJECTION_BASIS,
    }
    manifest.pop("manifest_digest", None)
    manifest["manifest_digest"] = _digest(manifest)
    return template_bytes


def _validate_page_template(
    template: Mapping[str, Any], manifest: Mapping[str, Any], candidate_items: list[dict[str, Any]]
) -> None:
    expected_keys = {
        "schema_version",
        "receipt_kind",
        "batch_id",
        "plan_digest",
        "prior_stage_projection_digest",
        "prior_stage_projection_digest_basis",
        "candidate_id_algorithm",
        "country",
        "locale",
        "candidates",
        "instructions",
    }
    if set(template) != expected_keys:
        raise PageReviewError("page-review template keys are invalid")
    if template.get("schema_version") != PAGE_TEMPLATE_SCHEMA or template.get("receipt_kind") != "page-review":
        raise PageReviewError("page-review template schema or kind is invalid")
    if template.get("batch_id") != manifest.get("batch_id") or template.get("plan_digest") != manifest.get("plan_digest"):
        raise PageReviewError("page-review template is not bound to the stage")
    if template.get("candidate_id_algorithm") != CANDIDATE_ID_ALGORITHM:
        raise PageReviewError("page-review candidate identity algorithm is invalid")
    for field in ("country", "locale", "instructions"):
        _require_string(template.get(field), f"page-review template.{field}")
    if template.get("country") != manifest.get("country") or template.get("locale") != manifest.get("locale"):
        raise PageReviewError("page-review template region does not match the stage")
    if template.get("prior_stage_projection_digest") != page_stage_projection_digest(manifest):
        raise PageReviewError("page-review template projection digest is invalid")
    if template.get("prior_stage_projection_digest_basis") != PAGE_PROJECTION_BASIS:
        raise PageReviewError("page-review template projection basis is invalid")
    binding = manifest.get("page_review_template_binding")
    if not isinstance(binding, dict) or binding.get("schema_version") != PAGE_PROJECTION_SCHEMA:
        raise PageReviewError("page-review template binding is invalid")
    if binding.get("sha256") != template.get("prior_stage_projection_digest") or binding.get("basis") != PAGE_PROJECTION_BASIS:
        raise PageReviewError("page-review template binding does not match the template")
    raw_items = template.get("candidates")
    if not isinstance(raw_items, list):
        raise PageReviewError("page-review template candidates must be a list")
    expected = sorted((_candidate_template_item(item) for item in candidate_items), key=lambda item: item["candidate_id"])
    if raw_items != expected:
        raise PageReviewError("page-review template candidates do not match the candidate projection")


def _validate_basic_channels(manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    channels = manifest.get("channels")
    if not isinstance(channels, list) or not channels:
        raise PageReviewError("stage-manifest.channels are missing")
    result: dict[str, dict[str, Any]] = {}
    for index, channel in enumerate(channels, start=1):
        if not isinstance(channel, dict):
            raise PageReviewError(f"stage-manifest.channels[{index}] is invalid")
        name = _require_string(channel.get("channel"), f"stage-manifest.channels[{index}].channel")
        if name in result or name not in {"manual-import", "reddit-oauth-search", "public-web-search-receipt"}:
            raise PageReviewError("stage-manifest channels are invalid")
        if channel.get("status") not in {"completed", "completed_empty"} or channel.get("waiting_for") != "page_review":
            raise PageReviewError("all page-review channels must be completed and waiting for page_review")
        if channel.get("executed") is not True:
            raise PageReviewError("page-review channels must be executed")
        for field in ("result_count", "candidate_contribution_count", "accepted_count"):
            value = channel.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise PageReviewError(f"channel {name}.{field} is invalid")
        if channel["accepted_count"] != channel["candidate_contribution_count"]:
            raise PageReviewError(f"channel {name} accepted count is inconsistent")
        result[name] = channel
    if manifest.get("pending_channels") != []:
        raise PageReviewError("page-review stage cannot have pending channels")
    return result


def _validate_page_semantics(
    manifest: Mapping[str, Any], raw_records: list[dict[str, Any]], candidates: list[CandidatePost]
) -> None:
    credentials = manifest.get("credentials")
    if not isinstance(credentials, dict) or set(credentials) != {"status", "source"}:
        raise PageReviewError("stage-manifest credentials are invalid")
    credentials_status = credentials.get("status")
    if credentials.get("source") != "environment" or credentials_status not in {"not_required", "available"}:
        raise PageReviewError("page-review stage cannot have missing source credentials")
    channels = _validate_basic_channels(manifest)
    records_by_origin: dict[str, list[dict[str, Any]]] = {}
    for record in raw_records:
        records_by_origin.setdefault(str(record.get("origin")), []).append(record)
    for name, channel in channels.items():
        if name == "manual-import":
            records = [*records_by_origin.get("plan.manual_link", []), *records_by_origin.get("manual_input", [])]
            accepted = sum(record.get("status") == "accepted" for record in records)
            if not records or any(record.get("status") == "invalid" for record in records):
                raise PageReviewError("manual page-review stage still has an input obligation")
            expected = (len(records), accepted)
        elif name == "reddit-oauth-search":
            records = records_by_origin.get("oauth_search", [])
            if credentials_status != "available":
                raise PageReviewError("OAuth page-review stage requires available credentials")
            accepted = sum(record.get("status") == "accepted" for record in records)
            expected = (len(records), accepted)
        else:
            records = records_by_origin.get("public_web_search_receipt", [])
            accepted = sum(record.get("status") == "accepted" for record in records)
            expected = (len(records), accepted)
        if (channel.get("result_count"), channel.get("candidate_contribution_count")) != expected:
            raise PageReviewError(f"channel {name} counts do not match raw discovery records")
        if channel.get("status") == "completed_empty" and channel.get("result_count") != 0:
            raise PageReviewError(f"channel {name} completed_empty has results")
        if channel.get("status") == "completed" and channel.get("result_count") == 0:
            raise PageReviewError(f"channel {name} completed has no results")
    query_receipts = manifest.get("query_receipts")
    if not isinstance(query_receipts, list):
        raise PageReviewError("stage-manifest.query_receipts are missing")
    seen: set[str] = set()
    for receipt in query_receipts:
        if not isinstance(receipt, dict):
            raise PageReviewError("query receipt is invalid")
        query_id = _require_string(receipt.get("query_id"), "query receipt.query_id")
        if query_id in seen:
            raise PageReviewError("query receipts contain duplicate query_id")
        seen.add(query_id)
        if receipt.get("accepted_count") != receipt.get("candidate_contribution_count"):
            raise PageReviewError("query receipt counts are inconsistent")
        for field in ("result_count", "candidate_contribution_count", "accepted_count"):
            value = receipt.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise PageReviewError("query receipt count is invalid")
    counts = manifest.get("counts")
    if not isinstance(counts, dict) or counts.get("accepted_count") != len(candidates) or counts.get("candidate_count") != len(candidates):
        raise PageReviewError("stage counts do not match candidates")
    if manifest.get("required_next_steps") != ["page_review"] or manifest.get("waiting_for") != "page_review" or manifest.get("state") != "waiting_for_page_review":
        raise PageReviewError("stage is not exactly waiting for page review")


def _validate_query_receipts_against_raw(
    manifest: Mapping[str, Any], raw_records: list[dict[str, Any]]
) -> None:
    """Recheck query receipts instead of treating their counters as assertions."""
    query_receipts = manifest.get("query_receipts")
    if not isinstance(query_receipts, list):
        raise PageReviewError("stage-manifest.query_receipts are missing")
    by_origin: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in raw_records:
        origin = record.get("origin")
        if origin == "oauth_search":
            by_origin.setdefault(("reddit-oauth-search", record["query_id"]), []).append(record)
        elif origin == "public_web_search_receipt":
            by_origin.setdefault(("public-web-search-receipt", record["query_id"]), []).append(record)
    seen: set[tuple[str, str]] = set()
    for index, receipt in enumerate(query_receipts, start=1):
        if not isinstance(receipt, dict):
            raise PageReviewError(f"query receipt {index} is invalid")
        channel = receipt.get("channel")
        query_id = receipt.get("query_id")
        if channel not in {"reddit-oauth-search", "public-web-search-receipt"} or not isinstance(query_id, str) or not query_id:
            raise PageReviewError(f"query receipt {index} lineage is invalid")
        key = (channel, query_id)
        if key in seen:
            raise PageReviewError("query receipts contain duplicate channel/query")
        seen.add(key)
        records = by_origin.get(key, [])
        result_count = receipt.get("result_count")
        contribution = receipt.get("candidate_contribution_count")
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in (result_count, contribution)):
            raise PageReviewError("query receipt counts are invalid")
        if result_count != len(records) or contribution != sum(record.get("status") == "accepted" for record in records):
            raise PageReviewError("query receipt counters do not match raw discovery records")
        if receipt.get("accepted_count") != contribution:
            raise PageReviewError("query receipt accepted count is inconsistent")
        expected_status = "completed_empty" if result_count == 0 else "completed"
        if receipt.get("status") != expected_status or receipt.get("executed") is not True:
            raise PageReviewError("query receipt execution status is inconsistent")
        if receipt.get("failed_count") != 0 or receipt.get("started_count") != 1 or receipt.get("completed_count") != 1 or receipt.get("empty_count") != int(result_count == 0):
            raise PageReviewError("query receipt lifecycle counters are inconsistent")
        requested = receipt.get("requested_limit")
        effective = receipt.get("effective_limit")
        maximum = 25 if channel == "reddit-oauth-search" else 100
        if isinstance(requested, bool) or not isinstance(requested, int) or not 1 <= requested <= maximum or effective != requested:
            raise PageReviewError("query receipt limits are inconsistent")
        expected_authorization = "reddit_bearer_token" if channel == "reddit-oauth-search" else "manual_receipt"
        if receipt.get("authorization") != expected_authorization:
            raise PageReviewError("query receipt authorization is inconsistent")
    # A completed-empty query has a valid receipt but intentionally contributes
    # no raw ledger rows.  Every non-empty raw origin still requires a receipt;
    # the public receipt lineage validator separately enforces exact plan
    # coverage for the empty query as well.
    if not set(by_origin) <= seen:
        raise PageReviewError("raw discovery query lineage is missing a query receipt")


def _validate_public_receipt_lineage(
    manifest: Mapping[str, Any],
    raw_records: list[dict[str, Any]],
    receipt: Mapping[str, Any],
) -> None:
    """Keep the P0-2c source receipt tied to the raw public ledger."""
    expected_keys = {
        "schema_version",
        "batch_id",
        "plan_digest",
        "prior_stage_manifest_digest",
        "provider",
        "actor",
        "observed_at",
        "queries",
    }
    if set(receipt) != expected_keys or receipt.get("schema_version") != "public_web_search_receipt_v1":
        raise PageReviewError("public Web Search receipt schema is invalid")
    if receipt.get("batch_id") != manifest.get("batch_id") or receipt.get("plan_digest") != manifest.get("plan_digest"):
        raise PageReviewError("public Web Search receipt is not bound to the page stage batch/plan")
    prior_stage = manifest.get("prior_stage")
    if not isinstance(prior_stage, dict) or receipt.get("prior_stage_manifest_digest") != prior_stage.get("manifest_digest"):
        raise PageReviewError("public Web Search receipt is not bound to its prior stage")
    provider = _require_string(receipt.get("provider"), "public receipt.provider")
    actor = receipt.get("actor")
    if not isinstance(actor, dict) or set(actor) != {"actor_type", "actor_id"}:
        raise PageReviewError("public receipt.actor is invalid")
    _require_string(actor.get("actor_type"), "public receipt.actor.actor_type")
    _require_string(actor.get("actor_id"), "public receipt.actor.actor_id")
    _validate_timezone_string(receipt.get("observed_at"), "public receipt.observed_at")
    receipt_summary = manifest.get("receipt")
    if (
        not isinstance(receipt_summary, dict)
        or receipt_summary.get("schema_version") != "public_web_search_receipt_v1"
        or receipt_summary.get("provider") != provider
        or receipt_summary.get("actor") != actor
        or receipt_summary.get("observed_at") != receipt.get("observed_at")
    ):
        raise PageReviewError("stage receipt summary does not match the public receipt artifact")
    specs = manifest.get("public_query_specs")
    if not isinstance(specs, list) or not specs:
        raise PageReviewError("public query specifications are missing")
    spec_by_id = {spec.get("query_id"): spec for spec in specs if isinstance(spec, dict)}
    queries = receipt.get("queries")
    if not isinstance(queries, list) or len(queries) != len(spec_by_id):
        raise PageReviewError("public receipt query coverage is invalid")
    raw_public = {
        record.get("source_record_id"): record
        for record in raw_records
        if record.get("origin") == "public_web_search_receipt"
    }
    receipt_source_ids: set[str] = set()
    receipt_query_ids: set[str] = set()
    for query in queries:
        if not isinstance(query, dict) or set(query) != {"query_id", "results"}:
            raise PageReviewError("public receipt query item is invalid")
        query_id = query.get("query_id")
        spec = spec_by_id.get(query_id)
        if spec is None or query_id in receipt_query_ids or not isinstance(query.get("results"), list):
            raise PageReviewError("public receipt query coverage is not exact")
        receipt_query_ids.add(query_id)
        if len(query["results"]) > spec.get("limit", 0):
            raise PageReviewError("public receipt exceeds its QuerySpec limit")
        for result in query["results"]:
            required_result_keys = {"source_record_id", "title", "url", "subreddit"}
            allowed_result_keys = required_result_keys | {"score", "comments"}
            if not isinstance(result, dict) or not required_result_keys <= set(result) <= allowed_result_keys:
                raise PageReviewError("public receipt result is invalid")
            source_id = result["source_record_id"]
            if not isinstance(source_id, str) or source_id in receipt_source_ids or source_id not in raw_public:
                raise PageReviewError("public receipt source_record_id is not unique and ledger-backed")
            receipt_source_ids.add(source_id)
            if not isinstance(result["title"], str) or not result["title"].strip() or len(result["title"]) > 500:
                raise PageReviewError("public receipt result title is invalid")
            try:
                canonical = canonicalize_reddit_url(result["url"])
            except (TypeError, ValueError) as exc:
                raise PageReviewError("public receipt result URL is invalid") from exc
            if canonical != result["url"] or not is_reddit_thread_url(result["url"]) or raw_public[source_id].get("canonical_url") != canonical:
                raise PageReviewError("public receipt URL does not match the raw ledger")
            if raw_public[source_id].get("title") != result["title"] or raw_public[source_id].get("query_id") != query_id:
                raise PageReviewError("public receipt result does not match the raw ledger")
            subreddit = result.get("subreddit")
            if not isinstance(subreddit, str) or subreddit.casefold() != str(spec.get("subreddit", "")).casefold():
                raise PageReviewError("public receipt result subreddit does not match the plan")
            for field in ("score", "comments"):
                if field in result and (
                    isinstance(result[field], bool)
                    or not isinstance(result[field], int)
                    or result[field] < 0
                ):
                    raise PageReviewError(f"public receipt result {field} is invalid")
    if receipt_query_ids != set(spec_by_id) or receipt_source_ids != set(raw_public):
        raise PageReviewError("public receipt and raw public ledger disagree")


def _validate_page_prior_run(run_dir: Path) -> _PagePrior:
    # Importing these helpers lazily avoids a discovery_run <-> page_review cycle
    # while preserving the already-tested P0-2c raw/candidate lineage checks.
    from .discovery_continue import (
        _load_jsonl,
        _validate_prior_candidates,
        _validate_raw_records,
    )

    if run_dir.is_symlink() or not run_dir.is_dir():
        raise PageReviewError("run-dir must be a regular directory")
    manifest_value, manifest_bytes = _read_json(run_dir / "stage-manifest.json", "stage-manifest.json")
    if not isinstance(manifest_value, dict):
        raise PageReviewError("stage-manifest.json must contain an object")
    manifest = manifest_value
    if manifest.get("schema_version") != "reddit-opportunity-radar.discovery-run/v1":
        raise PageReviewError("stage manifest schema is unsupported")
    if manifest.get("stage") != "discover" or manifest.get("state") != "waiting_for_page_review" or manifest.get("waiting_for") != "page_review":
        raise PageReviewError("run-dir is not a page-review checkpoint")
    if manifest.get("required_next_steps") != ["page_review"]:
        raise PageReviewError("page-review checkpoint has additional unresolved obligations")
    if "keyword_cluster_template_binding" in manifest:
        raise PageReviewError("page-review checkpoint has an unexpected keyword-cluster binding")
    for field in ("batch_id", "plan_digest", "source_config_digest", "country", "locale"):
        _require_string(manifest.get(field), f"stage-manifest.{field}")
    for field in ("generated_at", "started_at", "finished_at"):
        _validate_timezone_string(manifest.get(field), f"stage-manifest.{field}")
    if manifest.get("manifest_digest") != _digest({key: value for key, value in manifest.items() if key != "manifest_digest"}):
        raise PageReviewError("stage manifest digest does not match content")
    input_artifacts = manifest.get("input_artifacts")
    if not isinstance(input_artifacts, dict):
        raise PageReviewError("stage input artifacts are missing")
    for name in ("plan.json", "manifest.json"):
        descriptor = input_artifacts.get(name)
        if (
            not isinstance(descriptor, dict)
            or descriptor.get("mime") != "application/json"
            or not isinstance(descriptor.get("size"), int)
            or descriptor["size"] < 0
            or not isinstance(descriptor.get("sha256"), str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", descriptor["sha256"])
        ):
            raise PageReviewError(f"stage input artifact {name} is invalid")
    raw_records, raw_bytes = _load_jsonl(run_dir / "raw-discovery.jsonl")
    raw_counts = _validate_raw_records(raw_records, manifest["batch_id"])
    candidate_value, candidate_bytes = _read_json(run_dir / "candidates.json", "candidates.json")
    if not isinstance(candidate_value, list):
        raise PageReviewError("candidates.json must contain an array")
    artifacts = manifest.get("artifacts")
    output_artifacts = manifest.get("output_artifacts")
    if not isinstance(artifacts, dict) or artifacts != output_artifacts:
        raise PageReviewError("stage artifact projections are invalid")
    names = set(artifacts)
    if PAGE_TEMPLATE_NAME not in names or not {"raw-discovery.jsonl", "candidates.json"} <= names:
        raise PageReviewError("page-review template or candidate artifacts are missing")
    if any(name not in {"raw-discovery.jsonl", "candidates.json", PAGE_TEMPLATE_NAME, "public-web-search-receipt.json"} for name in names):
        raise PageReviewError("stage contains an unknown artifact")
    files = manifest.get("files")
    expected_files = [*names, "stage-manifest.json"]
    if (
        not isinstance(files, list)
        or not all(isinstance(name, str) for name in files)
        or len(files) != len(set(files))
        or set(files) != set(expected_files)
        or files[-1:] != ["stage-manifest.json"]
    ):
        raise PageReviewError("stage files do not match the artifact projection")
    _descriptor(
        artifacts["raw-discovery.jsonl"],
        name="raw-discovery.jsonl",
        data=raw_bytes,
        label="raw discovery",
        mime="application/jsonl",
    )
    _descriptor(artifacts["candidates.json"], name="candidates.json", data=candidate_bytes, label="candidates")
    template_value, template_bytes = _read_json(run_dir / PAGE_TEMPLATE_NAME, PAGE_TEMPLATE_NAME)
    if not isinstance(template_value, dict):
        raise PageReviewError("page-review template must contain an object")
    _descriptor(artifacts[PAGE_TEMPLATE_NAME], name=PAGE_TEMPLATE_NAME, data=template_bytes, label="page-review template")
    public_receipt_bytes: bytes | None = None
    public_receipt_artifact: dict[str, Any] | None = None
    if PUBLIC_RECEIPT_NAME in artifacts:
        public_name = PUBLIC_RECEIPT_NAME
        public_bytes = _read_regular(run_dir / public_name, public_name)
        _descriptor(
            artifacts[public_name],
            name=public_name,
            data=public_bytes,
            label="public Web Search receipt",
        )
        public_receipt_bytes = public_bytes
        public_receipt_artifact = copy.deepcopy(artifacts[public_name])
        try:
            public_value = _strict_json_loads(public_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, _DuplicateJSONKey) as exc:
            raise PageReviewError("public Web Search receipt is not valid JSON") from exc
        if not isinstance(public_value, dict) or public_value.get("schema_version") != "public_web_search_receipt_v1":
            raise PageReviewError("public Web Search receipt schema is invalid")
        _validate_public_receipt_lineage(manifest, raw_records, public_value)
    candidate_items = candidate_value
    accepted_raw = {record["source_record_id"]: record for record in raw_records if record.get("status") == "accepted"}
    raw_by_id = {record["source_record_id"]: record for record in raw_records}
    try:
        candidates = _validate_prior_candidates(
            candidate_items,
            batch_id=manifest["batch_id"],
            accepted_raw_records=accepted_raw,
            raw_records_by_id=raw_by_id,
        )
    except DiscoveryRunError as exc:
        raise PageReviewError(str(exc)) from exc
    counts = manifest.get("counts")
    if not isinstance(counts, dict) or counts != {
        "input_count": len(raw_records),
        "accepted_count": len(candidates),
        "candidate_count": len(candidates),
        "duplicate_count": raw_counts["duplicate"],
        "excluded_count": raw_counts["excluded"],
        "invalid_count": raw_counts["invalid"],
    }:
        raise PageReviewError("stage counts do not match discovery artifacts")
    _validate_page_semantics(manifest, raw_records, candidates)
    _validate_query_receipts_against_raw(manifest, raw_records)
    if "public-web-search-receipt" not in {channel["channel"] for channel in manifest["channels"]}:
        # Initial manual/OAuth checkpoints can use the already-proven semantic
        # validator.  Public continuations also contain public receipts, so
        # their mixed-channel relation is checked by the validator above.
        from .discovery_continue import _validate_prior_semantics

        try:
            state = _validate_prior_semantics(
                manifest,
                raw_records=raw_records,
                candidates=candidates,
            )
        except DiscoveryRunError as exc:
            raise PageReviewError(str(exc)) from exc
        if state.required_next_steps != ("page_review",):
            raise PageReviewError("initial page-review checkpoint has unresolved obligations")
    _validate_page_template(template_value, manifest, candidate_items)
    return _PagePrior(
        run_dir=run_dir,
        manifest=manifest,
        manifest_bytes=manifest_bytes,
        raw_bytes=raw_bytes,
        raw_records=raw_records,
        candidate_bytes=candidate_bytes,
        candidate_items=copy.deepcopy(candidate_items),
        candidates=candidates,
        template=template_value,
        template_bytes=template_bytes,
        template_artifact=copy.deepcopy(artifacts[PAGE_TEMPLATE_NAME]),
        public_receipt_bytes=public_receipt_bytes,
        public_receipt_artifact=public_receipt_artifact,
    )


_RECEIPT_KEYS = {
    "schema_version",
    "batch_id",
    "plan_digest",
    "prior_stage_manifest_digest",
    "reviewer",
    "reviewed_at",
    "items",
}
_ITEM_KEYS = {"candidate_id", "access_status", "review_status", "relevance", "summary"}


def _validate_page_receipt(path: Path, prior: _PagePrior) -> tuple[dict[str, Any], bytes, dict[str, Any]]:
    value, receipt_bytes = _read_json(path, "page-review receipt")
    if not isinstance(value, dict) or set(value) != _RECEIPT_KEYS:
        raise PageReviewError("page-review receipt keys are invalid")
    if value.get("schema_version") != PAGE_RECEIPT_SCHEMA:
        raise PageReviewError("page-review receipt schema is unsupported")
    if value.get("batch_id") != prior.manifest["batch_id"] or value.get("plan_digest") != prior.manifest["plan_digest"]:
        raise PageReviewError("page-review receipt is not bound to the stage")
    if value.get("prior_stage_manifest_digest") != prior.manifest["manifest_digest"]:
        raise PageReviewError("page-review receipt prior-stage digest is invalid")
    reviewer = value.get("reviewer")
    if not isinstance(reviewer, dict) or set(reviewer) != {"actor_type", "actor_id"}:
        raise PageReviewError("page-review receipt reviewer is invalid")
    _require_string(reviewer.get("actor_type"), "page-review reviewer.actor_type")
    _require_string(reviewer.get("actor_id"), "page-review reviewer.actor_id")
    _validate_timezone_string(value.get("reviewed_at"), "page-review reviewed_at")
    items = value.get("items")
    if not isinstance(items, list):
        raise PageReviewError("page-review receipt items must be a list")
    expected_ids = {item["candidate_id"] for item in prior.template["candidates"]}
    seen: set[str] = set()
    for index, item in enumerate(items, start=1):
        label = f"page-review receipt.items[{index}]"
        if not isinstance(item, dict) or set(item) != _ITEM_KEYS:
            raise PageReviewError(f"{label} keys are invalid")
        candidate_id = _require_string(item.get("candidate_id"), f"{label}.candidate_id")
        if candidate_id not in expected_ids or candidate_id in seen:
            raise PageReviewError("page-review receipt candidate coverage is not exact")
        seen.add(candidate_id)
        access = item.get("access_status")
        review = item.get("review_status")
        relevance = item.get("relevance")
        if access == "accessible":
            if review != "reviewed" or relevance not in {"relevant", "irrelevant"}:
                raise PageReviewError(f"{label} has an invalid accessible status combination")
        elif access in {"unavailable", "restricted"}:
            if review != "unavailable" or relevance != "unknown":
                raise PageReviewError(f"{label} has an invalid unavailable status combination")
        else:
            raise PageReviewError(f"{label}.access_status is invalid")
        summary = item.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 500:
            raise PageReviewError(f"{label}.summary must be a non-empty short summary")
    if seen != expected_ids or len(items) != len(expected_ids):
        raise PageReviewError("page-review receipt must cover every candidate exactly once")
    return value, receipt_bytes, _artifact(PAGE_RECEIPT_NAME, receipt_bytes, "application/json")


def _keyword_cluster_template(
    prior: _PagePrior, manifest: Mapping[str, Any], candidate_items: list[dict[str, Any]]
) -> bytes:
    relevant = []
    for item in sorted(candidate_items, key=lambda candidate: candidate["candidate_id"]):
        if item.get("relevance") != "relevant":
            continue
        refs = copy.deepcopy(item.get("discovery_refs", []))
        relevant.append(
            {
                "candidate_id": item["candidate_id"],
                "title": item["title"],
                "canonical_url": item["url"],
                "subreddit": item["subreddit"],
                "review_summary": item["review_summary"],
                "original_query": item.get("original_query", ""),
                "query_id": item.get("query_id", ""),
                "channel": item.get("channel", ""),
                "discovery_refs": refs,
            }
        )
    if not relevant:
        raise PageReviewError("cannot build keyword cluster template without relevant evidence")
    return _pretty_json(
        {
            "schema_version": KEYWORD_CLUSTER_TEMPLATE_SCHEMA,
            "receipt_kind": "keyword-cluster",
            "batch_id": prior.manifest["batch_id"],
            "plan_digest": prior.manifest["plan_digest"],
            "prior_stage_projection_digest": keyword_cluster_projection_digest(manifest),
            "prior_stage_projection_digest_basis": KEYWORD_PROJECTION_BASIS,
            "keyword_cluster_id_algorithm": KEYWORD_CLUSTER_ID_ALGORITHM,
            "country": prior.manifest["country"],
            "locale": prior.manifest["locale"],
            "candidates": relevant,
            "instructions": (
                "Human or an approved Skill must supply primary_keyword, intent, and pain_statement. "
                "The Python CLI does not interpret keyword meaning."
            ),
        }
    )


def continue_page_review(run_dir: Path, receipt: Path, output_dir: Path) -> DiscoveryRunResult:
    """Consume one exact page-review receipt and publish the next checkpoint."""
    prior = _validate_page_prior_run(Path(run_dir))
    receipt_value, receipt_bytes, receipt_artifact = _validate_page_receipt(Path(receipt), prior)
    receipt_by_id = {item["candidate_id"]: item for item in receipt_value["items"]}
    updated_items: list[dict[str, Any]] = []
    for original in prior.candidate_items:
        item = copy.deepcopy(original)
        decision = receipt_by_id[item["candidate_id"]]
        item.update(
            {
                "access_status": decision["access_status"],
                "review_status": decision["review_status"],
                "relevance": decision["relevance"],
                "review_summary": decision["summary"],
                "reviewer": copy.deepcopy(receipt_value["reviewer"]),
                "reviewed_at": receipt_value["reviewed_at"],
            }
        )
        updated_items.append(item)
    relevant_count = sum(
        item["relevance"] == "relevant"
        and item["access_status"] == "accessible"
        and item["review_status"] == "reviewed"
        for item in updated_items
    )
    raw_bytes = prior.raw_bytes
    candidate_bytes = _pretty_json(updated_items)
    output_artifacts = {
        "raw-discovery.jsonl": _artifact("raw-discovery.jsonl", raw_bytes, "application/jsonl"),
        "candidates.json": _artifact("candidates.json", candidate_bytes, "application/json"),
        PAGE_TEMPLATE_NAME: copy.deepcopy(prior.template_artifact),
        PAGE_RECEIPT_NAME: receipt_artifact,
    }
    if prior.public_receipt_bytes is not None and prior.public_receipt_artifact is not None:
        output_artifacts[PUBLIC_RECEIPT_NAME] = copy.deepcopy(prior.public_receipt_artifact)
    next_steps = ["expand_query_plan"] if relevant_count == 0 else ["keyword_cluster_receipt"]
    state = "waiting_for_expand_query_plan" if relevant_count == 0 else "waiting_for_keyword_cluster_receipt"
    manifest = copy.deepcopy(prior.manifest)
    prior_page_binding = manifest.pop("page_review_template_binding", None)
    preserved_files = ["raw-discovery.jsonl", "candidates.json", PAGE_TEMPLATE_NAME]
    if PUBLIC_RECEIPT_NAME in output_artifacts:
        preserved_files.append(PUBLIC_RECEIPT_NAME)
    preserved_files.extend([PAGE_RECEIPT_NAME, "stage-manifest.json"])
    prior_stage = {
        "stage": prior.manifest["stage"],
        "state": prior.manifest["state"],
        "manifest_digest": prior.manifest["manifest_digest"],
        "projection_digest": page_stage_projection_digest(prior.manifest),
        "input_artifacts": copy.deepcopy(prior.manifest.get("input_artifacts", {})),
        "artifacts": copy.deepcopy(prior.manifest["artifacts"]),
        "output_artifacts": copy.deepcopy(prior.manifest["output_artifacts"]),
        "files": copy.deepcopy(prior.manifest.get("files", [])),
    }
    if prior_page_binding is not None:
        prior_stage["page_review_template_binding"] = copy.deepcopy(prior_page_binding)
    if prior.manifest.get("prior_stage"):
        prior_stage["lineage"] = copy.deepcopy(prior.manifest["prior_stage"])
    manifest.update(
        {
            "stage": "page_review",
            "state": state,
            "waiting_for": next_steps[0],
            "generated_at": receipt_value["reviewed_at"],
            "started_at": receipt_value["reviewed_at"],
            "finished_at": receipt_value["reviewed_at"],
            "counts": {**prior.manifest["counts"], "relevant_count": relevant_count},
            "review": {
                "schema_version": PAGE_RECEIPT_SCHEMA,
                "reviewer": copy.deepcopy(receipt_value["reviewer"]),
                "reviewed_at": receipt_value["reviewed_at"],
                "relevant_count": relevant_count,
                "candidate_count": len(updated_items),
            },
            "required_next_steps": next_steps,
            "artifacts": output_artifacts,
            "output_artifacts": copy.deepcopy(output_artifacts),
            "files": preserved_files,
            "prior_stage": prior_stage,
        }
    )
    manifest["input_artifacts"] = copy.deepcopy(prior.manifest["input_artifacts"])
    manifest["input_artifacts"]["prior-stage-manifest.json"] = {
        "scope": "prior discovery page-review stage-manifest.json",
        "mime": "application/json",
        "size": len(prior.manifest_bytes),
        "sha256": _bytes_digest(prior.manifest_bytes),
    }
    manifest["input_artifacts"][PAGE_TEMPLATE_NAME] = copy.deepcopy(prior.template_artifact)
    manifest["input_artifacts"][PAGE_RECEIPT_NAME] = receipt_artifact
    if prior.public_receipt_artifact is not None:
        manifest["input_artifacts"][PUBLIC_RECEIPT_NAME] = copy.deepcopy(prior.public_receipt_artifact)
    manifest["limitations"] = [
        *prior.manifest.get("limitations", []),
        "page review receipt was consumed; keyword meaning and cluster labels remain a human or Skill responsibility",
    ]
    keyword_template_bytes = None
    if relevant_count:
        keyword_template_bytes = _keyword_cluster_template(prior, manifest, updated_items)
        keyword_artifact = _artifact(KEYWORD_CLUSTER_TEMPLATE_NAME, keyword_template_bytes, "application/json")
        manifest["artifacts"][KEYWORD_CLUSTER_TEMPLATE_NAME] = keyword_artifact
        manifest["output_artifacts"][KEYWORD_CLUSTER_TEMPLATE_NAME] = keyword_artifact
        manifest["files"].insert(-1, KEYWORD_CLUSTER_TEMPLATE_NAME)
        manifest["keyword_cluster_template_binding"] = {
            "schema_version": KEYWORD_CLUSTER_TEMPLATE_SCHEMA,
            "sha256": keyword_cluster_projection_digest(manifest),
            "basis": KEYWORD_PROJECTION_BASIS,
        }
    manifest.pop("manifest_digest", None)
    manifest["manifest_digest"] = _digest(manifest)
    try:
        _publish(
            Path(output_dir),
            raw_bytes=raw_bytes,
            candidate_bytes=candidate_bytes,
            manifest=manifest,
            receipt_bytes=prior.public_receipt_bytes,
            page_review_receipt_bytes=receipt_bytes,
            page_review_template_bytes=prior.template_bytes,
            keyword_cluster_template_bytes=keyword_template_bytes,
        )
    except DiscoveryRunError as exc:
        raise PageReviewError(str(exc)) from exc
    return DiscoveryRunResult(output_dir=Path(output_dir), stage_manifest=manifest)
