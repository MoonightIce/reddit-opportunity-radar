"""Controlled import of human/Skill keyword-cluster receipts.

The module is deliberately a receipt boundary.  It never derives keyword
meaning from a title, query, or summary; it only validates the supplied
semantic fields and carries the previously verified evidence projection
forward to the market-evidence boundary.
"""

from __future__ import annotations

import copy
import hashlib
import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .canonicalization import canonicalize_reddit_url, is_reddit_thread_url
from .candidate_identity import candidate_id_for_url
from .discovery_continue import (
    _load_jsonl,
    _validate_discovery_ref,
    _validate_raw_records,
)
from .discovery_plan import _bytes_digest, _digest
from .discovery_public import PUBLIC_CHANNEL, PUBLIC_RECEIPT_NAME
from .discovery_run import (
    DiscoveryRunError,
    DiscoveryRunResult,
    _artifact,
    _publish,
    _validate_timezone_string,
)
from .models import CandidatePost
from .page_review import (
    KEYWORD_CLUSTER_ID_ALGORITHM,
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    KEYWORD_CLUSTER_TEMPLATE_SCHEMA,
    KEYWORD_PROJECTION_BASIS,
    PAGE_RECEIPT_NAME,
    PAGE_RECEIPT_SCHEMA,
    PAGE_TEMPLATE_NAME,
    keyword_cluster_projection_digest,
)


KEYWORD_CLUSTER_RECEIPT_SCHEMA = "keyword_cluster_receipt_v1"
KEYWORD_CLUSTER_ID_PREFIX = "kwc_"
MARKET_EVIDENCE_TEMPLATE_NAME = "market-evidence-template.json"
MARKET_EVIDENCE_TEMPLATE_SCHEMA = "market_evidence_template_v1"
MARKET_PROJECTION_BASIS = (
    "sha256 of canonical keyword-cluster stage-manifest JSON after removing "
    "manifest_digest, market_evidence_template_binding, the market-evidence "
    "template descriptors from input/artifacts/output_artifacts, and the "
    "market-evidence template file entry"
)
_RECEIPT_KEYS = frozenset(
    {
        "schema_version",
        "batch_id",
        "plan_digest",
        "prior_stage_manifest_digest",
        "author",
        "generated_at",
        "clusters",
    }
)
_CLUSTER_KEYS = frozenset(
    {
        "primary_keyword",
        "variants",
        "intent",
        "pain_statement",
        "candidate_ids",
        "keyword_evidence",
    }
)
_EVIDENCE_KEYS = frozenset({"keyword", "candidate_ids"})
_INTENTS = frozenset(
    {"informational", "commercial", "transactional", "navigational", "local", "mixed"}
)
_ARTIFACT_MIMES = {
    "raw-discovery.jsonl": "application/jsonl",
}
_BASE_ARTIFACT_NAMES = {
    "raw-discovery.jsonl",
    "candidates.json",
    PAGE_TEMPLATE_NAME,
    PAGE_RECEIPT_NAME,
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    "keyword-cluster-receipt.json",
    "keyword-clusters.json",
    MARKET_EVIDENCE_TEMPLATE_NAME,
}


class KeywordClusterError(DiscoveryRunError):
    """Raised when a keyword-cluster receipt or prior stage is invalid."""


class _DuplicateJSONKey(ValueError):
    """Raised when a keyword-cluster artifact contains an ambiguous object."""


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
class _KeywordPrior:
    run_dir: Path
    manifest: dict[str, Any]
    manifest_bytes: bytes
    raw_records: list[dict[str, Any]]
    raw_bytes: bytes
    candidate_items: list[dict[str, Any]]
    candidate_bytes: bytes
    candidates: list[CandidatePost]
    relevant_by_id: dict[str, dict[str, Any]]
    page_template: dict[str, Any]
    page_template_bytes: bytes
    page_template_artifact: dict[str, Any]
    page_receipt: dict[str, Any]
    page_receipt_bytes: bytes
    page_receipt_artifact: dict[str, Any]
    public_receipt_bytes: bytes | None
    public_receipt_artifact: dict[str, Any] | None
    keyword_template: dict[str, Any]
    keyword_template_bytes: bytes
    keyword_template_artifact: dict[str, Any]


def _pretty_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def _read_regular(path: Path, label: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise KeywordClusterError(f"{label} must be a regular file")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise KeywordClusterError(f"could not read {label}") from exc


def _read_json(path: Path, label: str) -> tuple[Any, bytes]:
    data = _read_regular(path, label)
    try:
        value = _strict_json_loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, _DuplicateJSONKey) as exc:
        raise KeywordClusterError(f"{label} is not valid JSON") from exc
    return value, data


def _require_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise KeywordClusterError(f"{label} must be a non-empty string")
    return value.strip()


def _validate_descriptor(
    descriptor: Any,
    *,
    name: str,
    data: bytes,
    label: str,
) -> None:
    if not isinstance(descriptor, dict):
        raise KeywordClusterError(f"{label} descriptor is missing")
    expected_mime = _ARTIFACT_MIMES.get(name, "application/json")
    if descriptor.get("path") != name or descriptor.get("mime") != expected_mime:
        raise KeywordClusterError(f"{label} descriptor is invalid")
    if descriptor.get("size") != len(data) or descriptor.get("sha256") != _bytes_digest(data):
        raise KeywordClusterError(f"{label} descriptor does not match bytes")


def _display_keyword(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise KeywordClusterError(f"{label} must be a string")
    normalized = unicodedata.normalize("NFKC", value)
    normalized = " ".join(normalized.split())
    if not normalized:
        raise KeywordClusterError(f"{label} must be non-empty")
    if len(normalized) > 160:
        raise KeywordClusterError(f"{label} must be at most 160 characters")
    return normalized


def _normalized_keyword(value: Any, label: str) -> str:
    return _display_keyword(value, label).casefold()


def keyword_cluster_id_for(country: str, locale: str, primary_keyword: str) -> str:
    """Compute the only accepted cluster identity from the region and primary term."""
    normalized = _normalized_keyword(primary_keyword, "primary_keyword")
    payload = f"{country}\0{locale}\0{normalized}".encode("utf-8")
    return KEYWORD_CLUSTER_ID_PREFIX + hashlib.sha256(payload).hexdigest()


def market_evidence_projection(manifest: Mapping[str, Any]) -> dict[str, Any]:
    projection = copy.deepcopy(dict(manifest))
    projection.pop("manifest_digest", None)
    projection.pop("market_evidence_template_binding", None)
    for field in ("input_artifacts", "artifacts", "output_artifacts"):
        descriptors = projection.get(field)
        if isinstance(descriptors, dict):
            descriptors.pop(MARKET_EVIDENCE_TEMPLATE_NAME, None)
    files = projection.get("files")
    if isinstance(files, list):
        projection["files"] = [name for name in files if name != MARKET_EVIDENCE_TEMPLATE_NAME]
    return projection


def market_evidence_projection_digest(manifest: Mapping[str, Any]) -> str:
    return _digest(market_evidence_projection(manifest))


def _validate_input_artifacts(
    run_dir: Path,
    manifest: Mapping[str, Any],
    artifacts: Mapping[str, Any],
) -> None:
    input_artifacts = manifest.get("input_artifacts")
    if not isinstance(input_artifacts, dict):
        raise KeywordClusterError("stage input artifacts are missing")
    for name, descriptor in input_artifacts.items():
        if not isinstance(descriptor, dict) or "path" not in descriptor:
            continue
        path = descriptor.get("path")
        if path != name or not isinstance(path, str) or Path(path).is_absolute() or ".." in Path(path).parts:
            raise KeywordClusterError(f"input artifact {name} path is invalid")
        if name not in artifacts:
            raise KeywordClusterError(f"input artifact {name} is not in the current projection")
        data = _read_regular(run_dir / path, f"input artifact {name}")
        _validate_descriptor(descriptor, name=name, data=data, label=f"input artifact {name}")


def _candidate_template_items(candidate_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    expected: list[dict[str, Any]] = []
    for item in sorted(candidate_items, key=lambda candidate: candidate["candidate_id"]):
        if item.get("relevance") != "relevant":
            continue
        expected.append(
            {
                "candidate_id": item["candidate_id"],
                "title": item["title"],
                "canonical_url": item["url"],
                "subreddit": item["subreddit"],
                "review_summary": item["review_summary"],
                "original_query": item.get("original_query", ""),
                "query_id": item.get("query_id", ""),
                "channel": item.get("channel", ""),
                "discovery_refs": copy.deepcopy(item["discovery_refs"]),
            }
        )
    return expected


def _validate_reviewed_candidates(
    candidate_items: Any,
    raw_records: list[dict[str, Any]],
    batch_id: str,
) -> tuple[list[CandidatePost], dict[str, dict[str, Any]]]:
    if not isinstance(candidate_items, list) or not candidate_items:
        raise KeywordClusterError("page-stage candidates must be a non-empty array")
    raw_by_id = {record["source_record_id"]: record for record in raw_records}
    accepted_raw = {
        record["source_record_id"]: record
        for record in raw_records
        if record.get("status") == "accepted"
    }
    candidates: list[CandidatePost] = []
    relevant: dict[str, dict[str, Any]] = {}
    seen_urls: set[str] = set()
    seen_ids: set[str] = set()
    for index, item in enumerate(candidate_items, start=1):
        label = f"candidates.json[{index}]"
        if not isinstance(item, dict):
            raise KeywordClusterError(f"{label} must be an object")
        if item.get("batch_id") != batch_id:
            raise KeywordClusterError(f"{label}.batch_id does not match the run")
        title = _require_string(item.get("title"), f"{label}.title")
        raw_url = _require_string(item.get("url") or item.get("canonical_url"), f"{label}.url")
        try:
            canonical = canonicalize_reddit_url(raw_url)
        except (TypeError, ValueError) as exc:
            raise KeywordClusterError(f"{label}.url is invalid") from exc
        if canonical != raw_url or not is_reddit_thread_url(raw_url):
            raise KeywordClusterError(f"{label}.url must be a canonical Reddit thread URL")
        candidate_id = item.get("candidate_id")
        expected_id = candidate_id_for_url(canonical)
        if candidate_id != expected_id or candidate_id in seen_ids:
            raise KeywordClusterError(f"{label}.candidate_id is invalid or duplicated")
        seen_ids.add(candidate_id)
        if canonical in seen_urls:
            raise KeywordClusterError(f"{label}.url is duplicated")
        seen_urls.add(canonical)
        source_record_id = _require_string(item.get("source_record_id"), f"{label}.source_record_id")
        raw = accepted_raw.get(source_record_id)
        if raw is None:
            raise KeywordClusterError(f"{label}.source_record_id is not an accepted raw record")
        for field in (
            "title",
            "text",
            "subreddit",
            "channel",
            "source",
            "original_query",
            "discovery_method",
            "batch_id",
        ):
            if field in raw and item.get(field) != raw.get(field):
                raise KeywordClusterError(f"{label}.{field} does not match raw discovery")
        if raw.get("canonical_url") != canonical:
            raise KeywordClusterError(f"{label} does not match raw canonical URL")
        refs = item.get("discovery_refs")
        if not isinstance(refs, list) or not refs:
            raise KeywordClusterError(f"{label}.discovery_refs is missing")
        seen_refs: set[str] = set()
        for ref_index, ref in enumerate(refs, start=1):
            try:
                _validate_discovery_ref(ref, f"{label}.discovery_refs[{ref_index}]", batch_id)
            except DiscoveryRunError as exc:
                raise KeywordClusterError(str(exc)) from exc
            ref_id = ref["source_record_id"]
            if ref_id in seen_refs:
                raise KeywordClusterError(f"{label}.discovery_refs contains duplicates")
            seen_refs.add(ref_id)
            raw_ref = raw_by_id.get(ref_id)
            if raw_ref is None or raw_ref.get("status") not in {"accepted", "duplicate"}:
                raise KeywordClusterError(f"{label}.discovery_refs references invalid raw data")
            for field in (
                "query_id",
                "channel",
                "source",
                "original_query",
                "discovery_method",
                "batch_id",
            ):
                if ref.get(field) != raw_ref.get(field):
                    raise KeywordClusterError(f"{label}.discovery_refs lineage does not match raw data")
        access = item.get("access_status")
        review = item.get("review_status")
        relevance = item.get("relevance")
        if access == "accessible":
            if review != "reviewed" or relevance not in {"relevant", "irrelevant"}:
                raise KeywordClusterError(f"{label} has an invalid reviewed status combination")
        elif access in {"unavailable", "restricted"}:
            if review != "unavailable" or relevance != "unknown":
                raise KeywordClusterError(f"{label} has an invalid inaccessible status combination")
        else:
            raise KeywordClusterError(f"{label}.access_status is invalid")
        summary = item.get("review_summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 500:
            raise KeywordClusterError(f"{label}.review_summary is invalid")
        reviewer = item.get("reviewer")
        if not isinstance(reviewer, dict) or set(reviewer) != {"actor_type", "actor_id"}:
            raise KeywordClusterError(f"{label}.reviewer is invalid")
        _require_string(reviewer.get("actor_type"), f"{label}.reviewer.actor_type")
        _require_string(reviewer.get("actor_id"), f"{label}.reviewer.actor_id")
        _validate_timezone_string(item.get("reviewed_at"), f"{label}.reviewed_at")
        try:
            candidate = CandidatePost.from_mapping(item)
        except (TypeError, ValueError) as exc:
            raise KeywordClusterError(f"{label} cannot be normalized") from exc
        if not candidate.provenance_complete:
            raise KeywordClusterError(f"{label} has incomplete provenance")
        candidates.append(candidate)
        if access == "accessible" and review == "reviewed" and relevance == "relevant":
            relevant[candidate_id] = item
    if seen_urls != {record.get("canonical_url") for record in accepted_raw.values()}:
        raise KeywordClusterError("page-stage candidates and raw accepted records disagree")
    if not relevant:
        raise KeywordClusterError("page-stage has no relevant accessible reviewed evidence")
    return candidates, relevant


def _validate_keyword_template(
    template: Any,
    manifest: Mapping[str, Any],
    candidate_items: list[dict[str, Any]],
    prior_stage: Mapping[str, Any],
    template_bytes: bytes | None = None,
) -> None:
    expected_keys = {
        "schema_version",
        "receipt_kind",
        "batch_id",
        "plan_digest",
        "prior_stage_projection_digest",
        "prior_stage_projection_digest_basis",
        "keyword_cluster_id_algorithm",
        "country",
        "locale",
        "candidates",
        "instructions",
    }
    if not isinstance(template, dict) or set(template) != expected_keys:
        raise KeywordClusterError("keyword-cluster template keys are invalid")
    if template.get("schema_version") != KEYWORD_CLUSTER_TEMPLATE_SCHEMA or template.get("receipt_kind") != "keyword-cluster":
        raise KeywordClusterError("keyword-cluster template schema is invalid")
    for field in ("batch_id", "plan_digest", "country", "locale"):
        if template.get(field) != manifest.get(field):
            raise KeywordClusterError(f"keyword-cluster template.{field} does not match stage")
    if not isinstance(template.get("instructions"), str) or not template["instructions"].strip():
        raise KeywordClusterError("keyword-cluster template instructions are invalid")
    if template.get("prior_stage_projection_digest_basis") != KEYWORD_PROJECTION_BASIS:
        raise KeywordClusterError("keyword-cluster template projection basis is invalid")
    if template.get("keyword_cluster_id_algorithm") != KEYWORD_CLUSTER_ID_ALGORITHM:
        raise KeywordClusterError("keyword-cluster identity algorithm is invalid")
    expected_instructions = (
        "Human or an approved Skill must supply primary_keyword, intent, and pain_statement. "
        "The Python CLI does not interpret keyword meaning."
    )
    if template.get("instructions") != expected_instructions:
        raise KeywordClusterError("keyword-cluster template instructions are invalid")
    binding = manifest.get("keyword_cluster_template_binding")
    if not isinstance(binding, dict) or binding.get("schema_version") != KEYWORD_CLUSTER_TEMPLATE_SCHEMA:
        raise KeywordClusterError("prior keyword-cluster template binding is missing")
    if binding.get("basis") != KEYWORD_PROJECTION_BASIS:
        raise KeywordClusterError("prior keyword-cluster template binding basis is invalid")
    if template.get("prior_stage_projection_digest") != binding.get("sha256"):
        raise KeywordClusterError("keyword-cluster template binding does not match")
    if template.get("candidates") != _candidate_template_items(candidate_items):
        raise KeywordClusterError("keyword-cluster template candidate projection is invalid")
    if template_bytes is not None:
        expected_template = {
            "schema_version": KEYWORD_CLUSTER_TEMPLATE_SCHEMA,
            "receipt_kind": "keyword-cluster",
            "batch_id": manifest["batch_id"],
            "plan_digest": manifest["plan_digest"],
            "prior_stage_projection_digest": binding["sha256"],
            "prior_stage_projection_digest_basis": KEYWORD_PROJECTION_BASIS,
            "keyword_cluster_id_algorithm": KEYWORD_CLUSTER_ID_ALGORITHM,
            "country": manifest["country"],
            "locale": manifest["locale"],
            "candidates": _candidate_template_items(candidate_items),
            "instructions": expected_instructions,
        }
        if template_bytes != _pretty_json(expected_template):
            raise KeywordClusterError("keyword-cluster template bytes are not canonical")


def _validate_page_receipt_projection(
    receipt: Any,
    manifest: Mapping[str, Any],
    candidate_items: list[dict[str, Any]],
    prior_stage: Mapping[str, Any],
) -> None:
    expected = {"schema_version", "batch_id", "plan_digest", "prior_stage_manifest_digest", "reviewer", "reviewed_at", "items"}
    if not isinstance(receipt, dict) or set(receipt) != expected or receipt.get("schema_version") != PAGE_RECEIPT_SCHEMA:
        raise KeywordClusterError("page-review receipt projection is invalid")
    if receipt.get("batch_id") != manifest.get("batch_id") or receipt.get("plan_digest") != manifest.get("plan_digest"):
        raise KeywordClusterError("page-review receipt projection is not bound to stage")
    if receipt.get("prior_stage_manifest_digest") != prior_stage.get("manifest_digest"):
        raise KeywordClusterError("page-review receipt prior-stage digest is invalid")
    reviewer = receipt.get("reviewer")
    if not isinstance(reviewer, dict) or set(reviewer) != {"actor_type", "actor_id"}:
        raise KeywordClusterError("page-review receipt reviewer is invalid")
    _require_string(reviewer.get("actor_type"), "page-review receipt reviewer.actor_type")
    _require_string(reviewer.get("actor_id"), "page-review receipt reviewer.actor_id")
    _validate_timezone_string(receipt.get("reviewed_at"), "page-review receipt reviewed_at")
    review = manifest.get("review")
    if (
        not isinstance(review, dict)
        or review.get("reviewer") != reviewer
        or review.get("reviewed_at") != receipt.get("reviewed_at")
    ):
        raise KeywordClusterError("page-review summary does not match its receipt")
    items = receipt.get("items")
    if not isinstance(items, list) or len(items) != len(candidate_items):
        raise KeywordClusterError("page-review receipt coverage is invalid")
    by_id = {item["candidate_id"]: item for item in candidate_items}
    if any(
        item.get("reviewer") != reviewer or item.get("reviewed_at") != receipt.get("reviewed_at")
        for item in candidate_items
    ):
        raise KeywordClusterError("reviewed candidate metadata does not match page-review receipt")
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {"candidate_id", "access_status", "review_status", "relevance", "summary"}:
            raise KeywordClusterError("page-review receipt item shape is invalid")
        candidate_id = item.get("candidate_id")
        if candidate_id not in by_id or candidate_id in seen:
            raise KeywordClusterError("page-review receipt candidate coverage is not exact")
        seen.add(candidate_id)
        candidate = by_id[candidate_id]
        if (
            candidate.get("access_status") != item.get("access_status")
            or candidate.get("review_status") != item.get("review_status")
            or candidate.get("relevance") != item.get("relevance")
            or candidate.get("review_summary") != item.get("summary")
        ):
            raise KeywordClusterError("page-review receipt does not match reviewed candidates")
    if seen != set(by_id):
        raise KeywordClusterError("page-review receipt is missing candidates")


def _validate_page_template_projection(
    template: Any,
    manifest: Mapping[str, Any],
    candidate_items: list[dict[str, Any]],
    prior_stage: Mapping[str, Any],
) -> None:
    expected = {
        "schema_version", "receipt_kind", "batch_id", "plan_digest",
        "prior_stage_projection_digest", "prior_stage_projection_digest_basis",
        "candidate_id_algorithm", "country", "locale", "candidates", "instructions",
    }
    if not isinstance(template, dict) or set(template) != expected:
        raise KeywordClusterError("page-review template projection is invalid")
    if template.get("schema_version") != "page_review_template_v1" or template.get("receipt_kind") != "page-review":
        raise KeywordClusterError("page-review template schema is invalid")
    if template.get("batch_id") != manifest.get("batch_id") or template.get("plan_digest") != manifest.get("plan_digest"):
        raise KeywordClusterError("page-review template projection is not bound to stage")
    if template.get("country") != manifest.get("country") or template.get("locale") != manifest.get("locale"):
        raise KeywordClusterError("page-review template region is invalid")
    if template.get("candidate_id_algorithm") != "sha256(canonical Reddit URL UTF-8 bytes)":
        raise KeywordClusterError("page-review template candidate identity algorithm is invalid")
    page_binding = prior_stage.get("page_review_template_binding")
    if page_binding is None and isinstance(prior_stage.get("lineage"), dict):
        page_binding = prior_stage["lineage"].get("page_review_template_binding")
    if not isinstance(page_binding, dict) or page_binding.get("sha256") != template.get("prior_stage_projection_digest"):
        raise KeywordClusterError("page-review template lineage binding is invalid")
    expected_candidates = [
        {
            "candidate_id": item["candidate_id"],
            "title": item["title"],
            "canonical_url": item["url"],
            "subreddit": item["subreddit"],
        }
        for item in sorted(candidate_items, key=lambda candidate: candidate["candidate_id"])
    ]
    if template.get("candidates") != expected_candidates:
        raise KeywordClusterError("page-review template candidate projection is invalid")


def _validate_keyword_prior(run_dir: Path) -> _KeywordPrior:
    if run_dir.is_symlink() or not run_dir.is_dir():
        raise KeywordClusterError("run-dir must be a regular directory")
    manifest_value, manifest_bytes = _read_json(run_dir / "stage-manifest.json", "stage-manifest.json")
    if not isinstance(manifest_value, dict):
        raise KeywordClusterError("stage-manifest.json must contain an object")
    manifest = manifest_value
    if manifest.get("schema_version") != "reddit-opportunity-radar.discovery-run/v1":
        raise KeywordClusterError("stage manifest schema is unsupported")
    if manifest.get("stage") != "page_review" or manifest.get("state") != "waiting_for_keyword_cluster_receipt":
        raise KeywordClusterError("run-dir is not a keyword-cluster checkpoint")
    if manifest.get("waiting_for") != "keyword_cluster_receipt" or manifest.get("required_next_steps") != ["keyword_cluster_receipt"]:
        raise KeywordClusterError("page stage has unresolved or invalid obligations")
    for field in ("batch_id", "plan_digest", "source_config_digest", "country", "locale"):
        _require_string(manifest.get(field), f"stage-manifest.{field}")
    for field in ("generated_at", "started_at", "finished_at"):
        _validate_timezone_string(manifest.get(field), f"stage-manifest.{field}")
    if manifest.get("manifest_digest") != _digest({key: value for key, value in manifest.items() if key != "manifest_digest"}):
        raise KeywordClusterError("stage manifest digest does not match content")
    if "page_review_template_binding" in manifest:
        raise KeywordClusterError("consumed page-review binding is still active")
    binding = manifest.get("keyword_cluster_template_binding")
    if (
        not isinstance(binding, dict)
        or binding.get("schema_version") != KEYWORD_CLUSTER_TEMPLATE_SCHEMA
        or binding.get("basis") != KEYWORD_PROJECTION_BASIS
    ):
        raise KeywordClusterError("keyword-cluster template binding is invalid")
    if binding.get("sha256") != keyword_cluster_projection_digest(manifest):
        raise KeywordClusterError("keyword-cluster template projection digest is invalid")

    artifacts = manifest.get("artifacts")
    output_artifacts = manifest.get("output_artifacts")
    if not isinstance(artifacts, dict) or artifacts != output_artifacts:
        raise KeywordClusterError("stage artifact projections disagree")
    names = set(artifacts)
    required = {
        "raw-discovery.jsonl",
        "candidates.json",
        PAGE_TEMPLATE_NAME,
        PAGE_RECEIPT_NAME,
        KEYWORD_CLUSTER_TEMPLATE_NAME,
    }
    if not required <= names or not names <= {
        "raw-discovery.jsonl",
        "candidates.json",
        PAGE_TEMPLATE_NAME,
        PAGE_RECEIPT_NAME,
        PUBLIC_RECEIPT_NAME,
        KEYWORD_CLUSTER_TEMPLATE_NAME,
    }:
        raise KeywordClusterError("keyword-cluster stage artifacts are incomplete")
    if (PUBLIC_RECEIPT_NAME in names) != any(
        item.get("channel") == PUBLIC_CHANNEL for item in manifest.get("channels", []) if isinstance(item, dict)
    ):
        raise KeywordClusterError("public receipt artifact and channel projection disagree")
    files = manifest.get("files")
    if (
        not isinstance(files, list)
        or len(files) != len(set(files))
        or set(files) != names | {"stage-manifest.json"}
        or files[-1:] != ["stage-manifest.json"]
    ):
        raise KeywordClusterError("stage files do not match artifacts")
    _validate_input_artifacts(run_dir, manifest, artifacts)
    for name in names:
        data = _read_regular(run_dir / name, name)
        _validate_descriptor(artifacts[name], name=name, data=data, label=name)

    raw_records, raw_bytes = _load_jsonl(run_dir / "raw-discovery.jsonl")
    try:
        raw_counts = _validate_raw_records(raw_records, manifest["batch_id"])
    except DiscoveryRunError as exc:
        raise KeywordClusterError(str(exc)) from exc
    candidates_value, candidate_bytes = _read_json(run_dir / "candidates.json", "candidates.json")
    candidates, relevant = _validate_reviewed_candidates(candidates_value, raw_records, manifest["batch_id"])
    counts = manifest.get("counts")
    expected_counts = {
        "input_count": len(raw_records),
        "accepted_count": len(candidates),
        "candidate_count": len(candidates),
        "duplicate_count": raw_counts["duplicate"],
        "excluded_count": raw_counts["excluded"],
        "invalid_count": raw_counts["invalid"],
        "relevant_count": len(relevant),
    }
    if counts != expected_counts:
        raise KeywordClusterError("stage counts do not match page-stage artifacts")
    review = manifest.get("review")
    if not isinstance(review, dict) or review.get("candidate_count") != len(candidates) or review.get("relevant_count") != len(relevant):
        raise KeywordClusterError("page review summary does not match candidates")
    prior_stage = manifest.get("prior_stage")
    if not isinstance(prior_stage, dict) or prior_stage.get("stage") != "discover":
        raise KeywordClusterError("page-stage prior lineage is invalid")
    prior_artifacts = prior_stage.get("artifacts")
    if not isinstance(prior_artifacts, dict) or not set(prior_artifacts) <= names:
        raise KeywordClusterError("prior-stage artifacts are not carried forward")
    page_template_value, page_template_bytes = _read_json(run_dir / PAGE_TEMPLATE_NAME, PAGE_TEMPLATE_NAME)
    _validate_page_template_projection(page_template_value, manifest, candidates_value, prior_stage)
    page_receipt_value, page_receipt_bytes = _read_json(run_dir / PAGE_RECEIPT_NAME, PAGE_RECEIPT_NAME)
    _validate_page_receipt_projection(page_receipt_value, manifest, candidates_value, prior_stage)
    keyword_template_value, keyword_template_bytes = _read_json(
        run_dir / KEYWORD_CLUSTER_TEMPLATE_NAME, KEYWORD_CLUSTER_TEMPLATE_NAME
    )
    _validate_keyword_template(
        keyword_template_value,
        manifest,
        candidates_value,
        prior_stage,
        keyword_template_bytes,
    )
    public_bytes: bytes | None = None
    public_artifact: dict[str, Any] | None = None
    if PUBLIC_RECEIPT_NAME in names:
        public_bytes = _read_regular(run_dir / PUBLIC_RECEIPT_NAME, PUBLIC_RECEIPT_NAME)
        public_artifact = copy.deepcopy(artifacts[PUBLIC_RECEIPT_NAME])
        try:
            public_value = _strict_json_loads(public_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, _DuplicateJSONKey) as exc:
            raise KeywordClusterError("public Web Search receipt is not valid JSON") from exc
        from .page_review import _validate_public_receipt_lineage

        page_checkpoint = prior_stage
        public_context = copy.deepcopy(manifest)
        if isinstance(page_checkpoint.get("lineage"), dict):
            public_context["prior_stage"] = page_checkpoint["lineage"]
        elif isinstance(page_checkpoint.get("prior_stage"), dict):
            public_context["prior_stage"] = page_checkpoint["prior_stage"]
        else:
            raise KeywordClusterError("public receipt lineage is incomplete")
        try:
            _validate_public_receipt_lineage(public_context, raw_records, public_value)
        except DiscoveryRunError as exc:
            raise KeywordClusterError(str(exc)) from exc
    if binding.get("sha256") != keyword_template_value.get("prior_stage_projection_digest"):
        raise KeywordClusterError("keyword-cluster template and binding digest disagree")
    return _KeywordPrior(
        run_dir=run_dir,
        manifest=manifest,
        manifest_bytes=manifest_bytes,
        raw_records=raw_records,
        raw_bytes=raw_bytes,
        candidate_items=copy.deepcopy(candidates_value),
        candidate_bytes=candidate_bytes,
        candidates=candidates,
        relevant_by_id=relevant,
        page_template=page_template_value,
        page_template_bytes=page_template_bytes,
        page_template_artifact=copy.deepcopy(artifacts[PAGE_TEMPLATE_NAME]),
        page_receipt=page_receipt_value,
        page_receipt_bytes=page_receipt_bytes,
        page_receipt_artifact=copy.deepcopy(artifacts[PAGE_RECEIPT_NAME]),
        public_receipt_bytes=public_bytes,
        public_receipt_artifact=public_artifact,
        keyword_template=keyword_template_value,
        keyword_template_bytes=keyword_template_bytes,
        keyword_template_artifact=copy.deepcopy(artifacts[KEYWORD_CLUSTER_TEMPLATE_NAME]),
    )


def _validate_receipt(
    path: Path, prior: _KeywordPrior
) -> tuple[dict[str, Any], bytes, dict[str, Any], list[dict[str, Any]]]:
    value, data = _read_json(path, "keyword-cluster receipt")
    if not isinstance(value, dict) or set(value) != _RECEIPT_KEYS:
        raise KeywordClusterError("keyword-cluster receipt keys are invalid")
    if value.get("schema_version") != KEYWORD_CLUSTER_RECEIPT_SCHEMA:
        raise KeywordClusterError("keyword-cluster receipt schema is unsupported")
    if value.get("batch_id") != prior.manifest["batch_id"] or value.get("plan_digest") != prior.manifest["plan_digest"]:
        raise KeywordClusterError("keyword-cluster receipt batch/plan does not match")
    if value.get("prior_stage_manifest_digest") != prior.manifest["manifest_digest"]:
        raise KeywordClusterError("keyword-cluster receipt prior-stage digest does not match")
    author = value.get("author")
    if not isinstance(author, dict) or set(author) != {"actor_type", "actor_id"}:
        raise KeywordClusterError("keyword-cluster receipt author is invalid")
    _require_string(author.get("actor_type"), "keyword-cluster author.actor_type")
    _require_string(author.get("actor_id"), "keyword-cluster author.actor_id")
    _validate_timezone_string(value.get("generated_at"), "keyword-cluster generated_at")
    clusters = value.get("clusters")
    if not isinstance(clusters, list) or not clusters:
        raise KeywordClusterError("keyword-cluster receipt clusters must be non-empty")
    global_terms: set[str] = set()
    parsed: list[dict[str, Any]] = []
    relevant_ids = set(prior.relevant_by_id)
    for index, cluster in enumerate(clusters, start=1):
        label = f"keyword-cluster receipt.clusters[{index}]"
        if not isinstance(cluster, dict) or set(cluster) != _CLUSTER_KEYS:
            raise KeywordClusterError(f"{label} keys are invalid")
        primary_display = _display_keyword(cluster.get("primary_keyword"), f"{label}.primary_keyword")
        primary_norm = primary_display.casefold()
        variants = cluster.get("variants")
        if not isinstance(variants, list) or not all(isinstance(item, str) for item in variants):
            raise KeywordClusterError(f"{label}.variants must be a string array")
        display_terms = [primary_display]
        normalized_term_order = [primary_norm]
        normalized_terms = {primary_norm}
        for variant_index, variant in enumerate(variants, start=1):
            display = _display_keyword(variant, f"{label}.variants[{variant_index}]")
            normalized = display.casefold()
            if normalized in normalized_terms or normalized in global_terms:
                raise KeywordClusterError("keyword terms duplicate or conflict after normalization")
            normalized_terms.add(normalized)
            normalized_term_order.append(normalized)
            display_terms.append(display)
        if primary_norm in global_terms:
            raise KeywordClusterError("primary keyword duplicates a prior cluster")
        global_terms.update(normalized_terms)
        if cluster.get("intent") not in _INTENTS:
            raise KeywordClusterError(f"{label}.intent is invalid")
        pain = cluster.get("pain_statement")
        if not isinstance(pain, str) or not pain.strip() or len(pain) > 500:
            raise KeywordClusterError(f"{label}.pain_statement is invalid")
        candidate_ids = cluster.get("candidate_ids")
        if not isinstance(candidate_ids, list) or not candidate_ids or not all(isinstance(item, str) for item in candidate_ids):
            raise KeywordClusterError(f"{label}.candidate_ids is invalid")
        if len(candidate_ids) != len(set(candidate_ids)) or not set(candidate_ids) <= relevant_ids:
            raise KeywordClusterError(f"{label}.candidate_ids references invalid evidence")
        evidence = cluster.get("keyword_evidence")
        if not isinstance(evidence, list):
            raise KeywordClusterError(f"{label}.keyword_evidence must be an array")
        evidence_by_term: dict[str, list[str]] = {}
        for evidence_index, item in enumerate(evidence, start=1):
            evidence_label = f"{label}.keyword_evidence[{evidence_index}]"
            if not isinstance(item, dict) or set(item) != _EVIDENCE_KEYS:
                raise KeywordClusterError(f"{evidence_label} keys are invalid")
            keyword_display = _display_keyword(item.get("keyword"), f"{evidence_label}.keyword")
            keyword_norm = keyword_display.casefold()
            if keyword_norm not in normalized_terms or keyword_norm in evidence_by_term:
                raise KeywordClusterError(f"{evidence_label}.keyword does not exactly cover the cluster terms")
            evidence_ids = item.get("candidate_ids")
            if (
                not isinstance(evidence_ids, list)
                or not evidence_ids
                or not all(isinstance(candidate_id, str) for candidate_id in evidence_ids)
                or len(evidence_ids) != len(set(evidence_ids))
                or not set(evidence_ids) <= set(candidate_ids)
            ):
                raise KeywordClusterError(f"{evidence_label}.candidate_ids is invalid")
            evidence_by_term[keyword_norm] = sorted(evidence_ids)
        if set(evidence_by_term) != normalized_terms:
            raise KeywordClusterError(f"{label}.keyword_evidence does not exactly cover primary and variants")
        evidence_candidate_ids = {
            candidate_id
            for evidence_ids in evidence_by_term.values()
            for candidate_id in evidence_ids
        }
        if evidence_candidate_ids != set(candidate_ids):
            raise KeywordClusterError(
                f"{label}.keyword_evidence must cover every cluster candidate"
            )
        parsed.append(
            {
                "primary_keyword": primary_display,
                "variants": display_terms[1:],
                "intent": cluster["intent"],
                "pain_statement": pain.strip(),
                "candidate_ids": sorted(candidate_ids),
                "keyword_evidence": [
                    {"keyword": display_terms[term_index], "candidate_ids": evidence_by_term[term_norm]}
                    for term_index, term_norm in enumerate(normalized_term_order)
                ],
            }
        )
    referenced = {candidate_id for cluster in parsed for candidate_id in cluster["candidate_ids"]}
    if referenced != relevant_ids:
        raise KeywordClusterError("keyword-cluster receipt does not cover every relevant candidate")
    return value, data, _artifact("keyword-cluster-receipt.json", data, "application/json"), parsed


def _build_clusters(
    prior: _KeywordPrior,
    parsed_clusters: list[dict[str, Any]],
    receipt: Mapping[str, Any],
) -> list[dict[str, Any]]:
    author = copy.deepcopy(receipt["author"])
    generated_at = receipt["generated_at"]
    by_id = prior.relevant_by_id
    output: list[dict[str, Any]] = []
    for cluster in parsed_clusters:
        cluster_id = keyword_cluster_id_for(
            prior.manifest["country"], prior.manifest["locale"], cluster["primary_keyword"]
        )
        refs = [
            ref
            for candidate_id in cluster["candidate_ids"]
            for ref in by_id[candidate_id]["discovery_refs"]
        ]
        query_ids = sorted({ref["query_id"] for ref in refs})
        channels = sorted({ref["channel"] for ref in refs})
        output.append(
            {
                "cluster_id": cluster_id,
                "primary_keyword": cluster["primary_keyword"],
                "variants": cluster["variants"],
                "intent": cluster["intent"],
                "pain_statement": cluster["pain_statement"],
                "candidate_ids": cluster["candidate_ids"],
                "keyword_evidence": cluster["keyword_evidence"],
                "country": prior.manifest["country"],
                "locale": prior.manifest["locale"],
                "author": author,
                "generated_at": generated_at,
                "query_ids": query_ids,
                "channels": channels,
            }
        )
    return sorted(output, key=lambda item: item["cluster_id"])


def _build_market_template(
    prior: _KeywordPrior,
    manifest: Mapping[str, Any],
    clusters: list[dict[str, Any]],
) -> bytes:
    return _pretty_json(
        {
            "schema_version": MARKET_EVIDENCE_TEMPLATE_SCHEMA,
            "receipt_kind": "market-evidence",
            "batch_id": prior.manifest["batch_id"],
            "plan_digest": prior.manifest["plan_digest"],
            "prior_stage_projection_digest": market_evidence_projection_digest(manifest),
            "prior_stage_projection_digest_basis": MARKET_PROJECTION_BASIS,
            "country": prior.manifest["country"],
            "locale": prior.manifest["locale"],
            "clusters": [
                {
                    "cluster_id": cluster["cluster_id"],
                    "primary_keyword": cluster["primary_keyword"],
                    "variants": cluster["variants"],
                    "exact_keywords": [cluster["primary_keyword"], *cluster["variants"]],
                    "metric_slots": {
                        "search_volume": None,
                        "keyword_difficulty": None,
                        "cpc": None,
                        "serp_intent": None,
                    },
                }
                for cluster in clusters
            ],
            "instructions": (
                "Populate market evidence only through a later controlled receipt. "
                "No market metrics or pass/fail conclusion has been inferred."
            ),
        }
    )


def continue_keyword_cluster(run_dir: Path, receipt: Path, output_dir: Path) -> DiscoveryRunResult:
    """Consume one exact keyword-cluster receipt and await market-gate rules."""
    prior = _validate_keyword_prior(Path(run_dir))
    receipt_value, receipt_bytes, receipt_artifact, parsed_clusters = _validate_receipt(
        Path(receipt), prior
    )
    clusters = _build_clusters(prior, parsed_clusters, receipt_value)
    keyword_clusters_bytes = _pretty_json(clusters)

    prior_binding = copy.deepcopy(prior.manifest["keyword_cluster_template_binding"])
    prior_stage = {
        "stage": prior.manifest["stage"],
        "state": prior.manifest["state"],
        "waiting_for": prior.manifest.get("waiting_for"),
        "required_next_steps": copy.deepcopy(prior.manifest.get("required_next_steps")),
        "manifest_digest": prior.manifest["manifest_digest"],
        "projection_digest": prior_binding["sha256"],
        "input_artifacts": copy.deepcopy(prior.manifest.get("input_artifacts", {})),
        "artifacts": copy.deepcopy(prior.manifest["artifacts"]),
        "output_artifacts": copy.deepcopy(prior.manifest["output_artifacts"]),
        "files": copy.deepcopy(prior.manifest["files"]),
        "keyword_cluster_template_binding": prior_binding,
        "lineage": copy.deepcopy(prior.manifest.get("prior_stage", {})),
    }
    manifest = copy.deepcopy(prior.manifest)
    manifest.pop("keyword_cluster_template_binding", None)
    manifest.update(
        {
            "stage": "keyword_cluster",
            "keyword_cluster_id_algorithm": KEYWORD_CLUSTER_ID_ALGORITHM,
            "state": "waiting_for_market_gate_rules",
            "waiting_for": "market_gate_rules",
            "required_next_steps": ["market_gate_rules"],
            "generated_at": receipt_value["generated_at"],
            "started_at": receipt_value["generated_at"],
            "finished_at": receipt_value["generated_at"],
            "counts": {**prior.manifest["counts"], "keyword_cluster_count": len(clusters)},
            "adapter_versions": {
                **copy.deepcopy(prior.manifest.get("adapter_versions", {})),
                "keyword-cluster-receipt": "KeywordClusterReceipt/v1",
            },
            "receipt": {
                "schema_version": KEYWORD_CLUSTER_RECEIPT_SCHEMA,
                "author": copy.deepcopy(receipt_value["author"]),
                "generated_at": receipt_value["generated_at"],
            },
            "prior_stage": prior_stage,
            "limitations": [
                *prior.manifest.get("limitations", []),
                "keyword meanings were supplied by the receipt author; the CLI did not infer semantics",
                "market evidence is planned only; no search volume, difficulty, CPC, or SERP result has been collected",
            ],
        }
    )
    output_artifacts = {
        **copy.deepcopy(prior.manifest["artifacts"]),
        "keyword-cluster-receipt.json": receipt_artifact,
        "keyword-clusters.json": _artifact("keyword-clusters.json", keyword_clusters_bytes, "application/json"),
    }
    manifest["artifacts"] = output_artifacts
    manifest["output_artifacts"] = copy.deepcopy(output_artifacts)
    manifest["files"] = [
        name
        for name in (
            "raw-discovery.jsonl",
            "candidates.json",
            PAGE_TEMPLATE_NAME,
            PUBLIC_RECEIPT_NAME,
            PAGE_RECEIPT_NAME,
            KEYWORD_CLUSTER_TEMPLATE_NAME,
            "keyword-cluster-receipt.json",
            "keyword-clusters.json",
        )
        if name in output_artifacts
    ] + [MARKET_EVIDENCE_TEMPLATE_NAME, "stage-manifest.json"]
    manifest["input_artifacts"] = copy.deepcopy(prior.manifest.get("input_artifacts", {}))
    manifest["input_artifacts"]["prior-stage-manifest.json"] = {
        "scope": "prior page-review stage-manifest.json",
        "mime": "application/json",
        "size": len(prior.manifest_bytes),
        "sha256": _bytes_digest(prior.manifest_bytes),
    }
    manifest["input_artifacts"][KEYWORD_CLUSTER_TEMPLATE_NAME] = copy.deepcopy(
        prior.keyword_template_artifact
    )
    manifest["input_artifacts"]["keyword-cluster-receipt.json"] = receipt_artifact
    market_template_bytes = _build_market_template(prior, manifest, clusters)
    market_artifact = _artifact(MARKET_EVIDENCE_TEMPLATE_NAME, market_template_bytes, "application/json")
    manifest["artifacts"][MARKET_EVIDENCE_TEMPLATE_NAME] = market_artifact
    manifest["output_artifacts"][MARKET_EVIDENCE_TEMPLATE_NAME] = copy.deepcopy(market_artifact)
    manifest["market_evidence_template_binding"] = {
        "schema_version": MARKET_EVIDENCE_TEMPLATE_SCHEMA,
        "sha256": market_evidence_projection_digest(manifest),
        "basis": MARKET_PROJECTION_BASIS,
    }
    manifest.pop("manifest_digest", None)
    manifest["manifest_digest"] = _digest(manifest)
    try:
        _publish(
            Path(output_dir),
            raw_bytes=prior.raw_bytes,
            candidate_bytes=prior.candidate_bytes,
            page_review_template_bytes=prior.page_template_bytes,
            receipt_bytes=prior.public_receipt_bytes,
            page_review_receipt_bytes=prior.page_receipt_bytes,
            keyword_cluster_template_bytes=prior.keyword_template_bytes,
            keyword_cluster_receipt_bytes=receipt_bytes,
            keyword_clusters_bytes=keyword_clusters_bytes,
            market_evidence_template_bytes=market_template_bytes,
            manifest=manifest,
        )
    except DiscoveryRunError as exc:
        raise KeywordClusterError(str(exc)) from exc
    return DiscoveryRunResult(output_dir=Path(output_dir), stage_manifest=manifest)
