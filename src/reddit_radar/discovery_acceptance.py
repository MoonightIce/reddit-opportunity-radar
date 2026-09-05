"""Independent, read-only acceptance of the completed discovery chain."""

from __future__ import annotations

import copy
import datetime as _dt
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .discovery_continue import _validate_raw_records
from .discovery_plan import _bytes_digest, _digest
from .discovery_run import DiscoveryRunError
from .keyword_cluster import (
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    KEYWORD_CLUSTER_TEMPLATE_SCHEMA,
    MARKET_EVIDENCE_TEMPLATE_NAME,
    MARKET_EVIDENCE_TEMPLATE_SCHEMA,
    MARKET_PROJECTION_BASIS,
    _build_clusters,
    _pretty_json,
    _validate_keyword_template,
    _validate_page_receipt_projection,
    _validate_page_template_projection,
    _validate_receipt,
    _validate_reviewed_candidates,
)
from .market_evidence import (
    MARKET_EVIDENCE_RECEIPT_NAME,
    MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME,
    MARKET_GATE_NAME,
    MARKET_GATE_SCHEMA,
    MarketEvidenceError,
    _RulesStage,
    _actor,
    _expected_rules_template,
    _parse_time,
    _read_regular,
    _read_strict_json,
    _validate_and_compute,
    _validate_rules,
    _validate_rules_receipt_projection,
)
from .market_gate_rules import (
    MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
    MARKET_GATE_RULES_RECEIPT_NAME,
)
from .page_review import (
    KEYWORD_PROJECTION_BASIS,
    PAGE_PROJECTION_BASIS,
    PAGE_PROJECTION_SCHEMA,
    _validate_public_receipt_lineage,
)


ACCEPTANCE_SCHEMA = "discovery_acceptance_v1"
RUN_SCHEMA = "reddit-opportunity-radar.discovery-run/v1"
_PUBLIC_RECEIPT_NAME = "public-web-search-receipt.json"
_FINAL_ARTIFACTS = {
    "raw-discovery.jsonl",
    "candidates.json",
    "page-review-template.json",
    "page-review-receipt.json",
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    "keyword-cluster-receipt.json",
    "keyword-clusters.json",
    MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
    MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME,
    MARKET_GATE_RULES_RECEIPT_NAME,
    MARKET_EVIDENCE_RECEIPT_NAME,
    MARKET_GATE_NAME,
}
_PATHLESS_INPUTS = {"plan.json", "manifest.json", "prior-stage-manifest.json", "manual-input"}
_ARTIFACT_DESCRIPTOR_KEYS = {"path", "mime", "size", "sha256"}
_PAGE_REVIEW_FIELDS = frozenset(
    {
        "access_status",
        "review_status",
        "relevance",
        "review_summary",
        "reviewer",
        "reviewed_at",
    }
)


class DiscoveryAcceptanceError(DiscoveryRunError):
    """Raised for technical evidence-chain failures, not a failed business Gate."""


@dataclass(frozen=True)
class DiscoveryAcceptanceResult:
    schema_version: str
    batch_id: str
    plan_digest: str
    source_config_digest: str
    market_stage_manifest_digest: str
    rules_digest: str
    market_evidence_receipt_digest: str
    market_gate_digest: str
    market_gate_evaluated_at: str
    issued_at: str
    outcome: str
    checks_digest: str
    evidence_artifacts_digest: str
    evidence_artifacts: dict[str, dict[str, Any]]
    counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "batch_id": self.batch_id,
            "plan_digest": self.plan_digest,
            "source_config_digest": self.source_config_digest,
            "market_stage_manifest_digest": self.market_stage_manifest_digest,
            "rules_digest": self.rules_digest,
            "market_evidence_receipt_digest": self.market_evidence_receipt_digest,
            "market_gate_digest": self.market_gate_digest,
            "market_gate_evaluated_at": self.market_gate_evaluated_at,
            "issued_at": self.issued_at,
            "outcome": self.outcome,
            "checks_digest": self.checks_digest,
            "evidence_artifacts_digest": self.evidence_artifacts_digest,
            "evidence_artifacts": copy.deepcopy(self.evidence_artifacts),
            "counts": copy.deepcopy(self.counts),
        }


# The design calls the signed business record a receipt; retain the Result
# name for callers that use the repository's existing result convention.
DiscoveryAcceptanceReceipt = DiscoveryAcceptanceResult


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DiscoveryAcceptanceError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_nonfinite(value: str) -> None:
    raise DiscoveryAcceptanceError(f"non-finite JSON number is not allowed: {value}")


def _read_json(path: Path, label: str) -> tuple[Any, bytes]:
    data = _read_regular(path, label)
    try:
        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nonfinite,
        )
    except DiscoveryAcceptanceError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise DiscoveryAcceptanceError(f"{label} is not valid strict JSON") from exc
    return value, data


def _load_strict_jsonl(path: Path) -> tuple[list[dict[str, Any]], bytes]:
    """Load the raw ledger without allowing duplicate keys or non-finite values."""
    data = _read_regular(path, path.name)
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise DiscoveryAcceptanceError("raw-discovery.jsonl is not UTF-8") from exc
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(
                line,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_nonfinite,
            )
        except DiscoveryAcceptanceError:
            raise
        except (json.JSONDecodeError, ValueError) as exc:
            raise DiscoveryAcceptanceError(
                f"raw-discovery.jsonl line {line_number} is not strict JSON"
            ) from exc
        if not isinstance(value, dict):
            raise DiscoveryAcceptanceError(
                f"raw-discovery.jsonl line {line_number} must be an object"
            )
        records.append(value)
    return records, data


def _require_sha(value: Any, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise DiscoveryAcceptanceError(f"{label} is not a sha256 digest")
    return value


def _artifact(run_dir: Path, artifacts: dict[str, Any], name: str) -> bytes:
    if name not in artifacts:
        raise DiscoveryAcceptanceError(f"missing artifact descriptor: {name}")
    data = _read_regular(run_dir / name, name)
    descriptor = artifacts[name]
    expected_mime = "application/jsonl" if name == "raw-discovery.jsonl" else "application/json"
    if (
        not isinstance(descriptor, dict)
        or set(descriptor) != _ARTIFACT_DESCRIPTOR_KEYS
        or descriptor.get("path") != name
        or descriptor.get("mime") != expected_mime
        or descriptor.get("size") != len(data)
        or descriptor.get("sha256") != _bytes_digest(data)
    ):
        raise DiscoveryAcceptanceError(f"artifact descriptor does not match bytes: {name}")
    return data


def _validate_output_path(output: Path) -> tuple[Path, Path]:
    raw = os.fspath(output)
    if "\0" in raw or any(part == ".." for part in Path(raw).parts):
        raise DiscoveryAcceptanceError("acceptance output path traversal is forbidden")
    target = Path(raw)
    if os.path.lexists(target):
        raise DiscoveryAcceptanceError("acceptance output already exists")
    lexical = target if target.is_absolute() else Path.cwd() / target
    anchor_reached = False
    probe = Path(lexical.anchor)
    for part in lexical.parts:
        if part == lexical.anchor:
            continue
        probe /= part
        if probe.is_symlink():
            # macOS commonly exposes /var and /tmp as leading compatibility
            # symlinks.  User-controlled symlinks after the first real
            # directory remain forbidden.
            if anchor_reached:
                raise DiscoveryAcceptanceError("acceptance output must not traverse a symlink")
            continue
        if probe.exists():
            anchor_reached = True
    return target, target.parent


def _validate_run_path(run_dir: Path) -> None:
    if run_dir.is_symlink() or not run_dir.is_dir():
        raise DiscoveryAcceptanceError("run-dir must be a regular directory")
    lexical = run_dir if run_dir.is_absolute() else Path.cwd() / run_dir
    probe = Path(lexical.anchor)
    anchor_reached = False
    for part in lexical.parts:
        if part == lexical.anchor:
            continue
        probe /= part
        if probe.is_symlink():
            if anchor_reached:
                raise DiscoveryAcceptanceError("run-dir must not traverse a symlink")
            continue
        if probe.exists():
            anchor_reached = True


def _validate_stage_summary(
    value: Any,
    *,
    stage: str,
    state: str,
    waiting_for: str | None,
    required_next_steps: list[str] | None,
    label: str,
) -> None:
    if not isinstance(value, dict):
        raise DiscoveryAcceptanceError(f"{label} is missing")
    if value.get("stage") != stage or value.get("state") != state:
        raise DiscoveryAcceptanceError(f"{label} stage/state is invalid")
    if waiting_for is not None and value.get("waiting_for") != waiting_for:
        raise DiscoveryAcceptanceError(f"{label} waiting_for is invalid")
    if required_next_steps is not None and value.get("required_next_steps") != required_next_steps:
        raise DiscoveryAcceptanceError(f"{label} required_next_steps are invalid")
    _require_sha(value.get("manifest_digest"), f"{label}.manifest_digest")
    projection = value.get("projection_digest")
    if projection is not None:
        _require_sha(projection, f"{label}.projection_digest")


def _validate_embedded_input_projection(
    inputs: Any,
    embedded_artifacts: Any,
    current_artifacts: dict[str, Any],
    label: str,
) -> None:
    if not isinstance(inputs, dict) or not isinstance(embedded_artifacts, dict):
        raise DiscoveryAcceptanceError(f"{label} input/artifact projections are missing")
    for name, descriptor in inputs.items():
        if not isinstance(descriptor, dict):
            raise DiscoveryAcceptanceError(f"{label} input artifact {name} is invalid")
        if name not in embedded_artifacts and name not in _PATHLESS_INPUTS:
            raise DiscoveryAcceptanceError(f"{label} has an unknown input artifact: {name}")
        if "path" in descriptor:
            if set(descriptor) != _ARTIFACT_DESCRIPTOR_KEYS:
                raise DiscoveryAcceptanceError(f"{label} input artifact {name} descriptor keys are invalid")
            if (
                descriptor.get("path") != name
                or Path(name).is_absolute()
                or ".." in Path(name).parts
                or descriptor.get("mime")
                != ("application/jsonl" if name == "raw-discovery.jsonl" else "application/json")
            ):
                raise DiscoveryAcceptanceError(f"{label} input artifact {name} descriptor is invalid")
            if (
                isinstance(descriptor.get("size"), bool)
                or not isinstance(descriptor.get("size"), int)
                or descriptor["size"] < 0
            ):
                raise DiscoveryAcceptanceError(f"{label} input artifact {name}.size is invalid")
            _require_sha(descriptor.get("sha256"), f"{label} input artifact {name}.sha256")
            if name not in embedded_artifacts or name not in current_artifacts:
                raise DiscoveryAcceptanceError(f"{label} input artifact {name} is not local")
            if descriptor != embedded_artifacts[name] or descriptor != current_artifacts[name]:
                raise DiscoveryAcceptanceError(f"{label} input artifact {name} is inconsistent")
            continue
        expected_keys = (
            {"scope", "format", "size", "sha256"}
            if name == "manual-input"
            else {"scope", "mime", "size", "sha256"}
        )
        if set(descriptor) != expected_keys:
            raise DiscoveryAcceptanceError(f"{label} input artifact {name} descriptor keys are invalid")
        _require_sha(descriptor.get("sha256"), f"{label} input artifact {name}.sha256")
        if isinstance(descriptor.get("size"), bool) or not isinstance(descriptor.get("size"), int) or descriptor["size"] < 0:
            raise DiscoveryAcceptanceError(f"{label} input artifact {name}.size is invalid")


def _validate_historical_projection(
    value: Any,
    current_artifacts: dict[str, Any],
    *,
    expected_artifacts: set[str],
    label: str,
    pre_review_candidate_bytes: bytes | None = None,
    files_include_stage_manifest: bool = False,
    require_files: bool = True,
    require_inputs: bool = False,
) -> None:
    """Validate a carried stage projection against the final local evidence.

    A lineage summary is not trusted merely because its artifact names look
    right.  It is a bounded projection of a prior stage: both descriptor maps
    must agree, every descriptor must have the exact closed shape, and every
    carried local artifact must point at the bytes that are still present in
    the final projection.  The pre-page-review candidate projection is
    reconstructed from the final reviewed candidate list with the exact
    discovery encoder; it is not a skipped consistency check.
    """
    if not isinstance(value, dict):
        raise DiscoveryAcceptanceError(f"{label} projection is missing")
    artifacts = value.get("artifacts")
    output_artifacts = value.get("output_artifacts")
    if not isinstance(artifacts, dict) or output_artifacts != artifacts:
        raise DiscoveryAcceptanceError(f"{label} artifact projections disagree")
    if set(artifacts) != expected_artifacts:
        raise DiscoveryAcceptanceError(f"{label} artifact set is invalid")

    comparison_artifacts = current_artifacts
    if pre_review_candidate_bytes is not None:
        comparison_artifacts = dict(current_artifacts)
        comparison_artifacts["candidates.json"] = {
            "path": "candidates.json",
            "mime": "application/json",
            "size": len(pre_review_candidate_bytes),
            "sha256": _bytes_digest(pre_review_candidate_bytes),
        }

    for name, descriptor in artifacts.items():
        if not isinstance(descriptor, dict) or set(descriptor) != _ARTIFACT_DESCRIPTOR_KEYS:
            raise DiscoveryAcceptanceError(f"{label} artifact descriptor is invalid: {name}")
        if descriptor.get("path") != name or Path(name).is_absolute() or ".." in Path(name).parts:
            raise DiscoveryAcceptanceError(f"{label} artifact path is invalid: {name}")
        expected_mime = "application/jsonl" if name == "raw-discovery.jsonl" else "application/json"
        if descriptor.get("mime") != expected_mime:
            raise DiscoveryAcceptanceError(f"{label} artifact MIME is invalid: {name}")
        if (
            isinstance(descriptor.get("size"), bool)
            or not isinstance(descriptor.get("size"), int)
            or descriptor["size"] < 0
        ):
            raise DiscoveryAcceptanceError(f"{label} artifact size is invalid: {name}")
        _require_sha(descriptor.get("sha256"), f"{label} artifact {name}.sha256")
        if name not in comparison_artifacts:
            raise DiscoveryAcceptanceError(f"{label} artifact is not carried forward: {name}")
        if descriptor != comparison_artifacts[name]:
            raise DiscoveryAcceptanceError(
                f"{label} artifact descriptor does not match expected bytes: {name}"
            )

    files = value.get("files")
    if files is None:
        if require_files:
            raise DiscoveryAcceptanceError(f"{label}.files is missing")
    else:
        if not isinstance(files, list) or any(not isinstance(name, str) for name in files):
            raise DiscoveryAcceptanceError(f"{label}.files is invalid")
        if len(files) != len(set(files)):
            raise DiscoveryAcceptanceError(f"{label}.files contains duplicates")
        expected_files = set(expected_artifacts)
        if files_include_stage_manifest:
            expected_files.add("stage-manifest.json")
        if set(files) != expected_files:
            raise DiscoveryAcceptanceError(f"{label}.files does not match artifacts")
        if files_include_stage_manifest and files[-1:] != ["stage-manifest.json"]:
            raise DiscoveryAcceptanceError(f"{label}.files must end with stage-manifest.json")

    inputs = value.get("input_artifacts")
    if inputs is None:
        if require_inputs:
            raise DiscoveryAcceptanceError(f"{label}.input_artifacts is missing")
    else:
        _validate_embedded_input_projection(
            inputs,
            artifacts,
            comparison_artifacts,
            label,
        )


def _rebuild_pre_review_candidate_bytes(candidate_items: Any) -> bytes:
    """Recreate the discovery candidate projection before page-review fields."""
    if not isinstance(candidate_items, list):
        raise DiscoveryAcceptanceError("candidates.json must contain an array")
    pre_review_items: list[dict[str, Any]] = []
    for index, item in enumerate(candidate_items, start=1):
        if not isinstance(item, dict):
            raise DiscoveryAcceptanceError(f"candidates.json[{index}] must be an object")
        pre_review_item = {
            key: value for key, value in item.items() if key not in _PAGE_REVIEW_FIELDS
        }
        # Discovery itself emits these two boundary states; page review
        # changes them in place rather than introducing them for the first
        # time.  Reapply the producer's defaults after removing the review
        # projection fields.
        pre_review_item["review_status"] = "pending"
        pre_review_item["access_status"] = "unknown"
        pre_review_items.append(pre_review_item)
    return _pretty_json(pre_review_items)


def _validate_final_stage(run_dir: Path) -> tuple[dict[str, Any], bytes, dict[str, Any], dict[str, bytes]]:
    run_dir = Path(run_dir)
    _validate_run_path(run_dir)
    manifest, manifest_bytes = _read_json(run_dir / "stage-manifest.json", "stage-manifest.json")
    if not isinstance(manifest, dict) or manifest.get("schema_version") != RUN_SCHEMA:
        raise DiscoveryAcceptanceError("market stage manifest schema is invalid")
    if (
        manifest.get("stage") != "market_gate"
        or manifest.get("state") != "ready_for_acceptance"
        or manifest.get("waiting_for") != "discovery_acceptance"
        or manifest.get("required_next_steps") != ["discovery_acceptance"]
    ):
        raise DiscoveryAcceptanceError("run-dir is not a completed market stage")
    for field in ("batch_id", "plan_digest", "source_config_digest", "country", "locale"):
        if not isinstance(manifest.get(field), str) or not manifest[field].strip():
            raise DiscoveryAcceptanceError(f"stage-manifest.{field} is invalid")
    for field in ("plan_digest", "source_config_digest"):
        _require_sha(manifest[field], f"stage-manifest.{field}")
    for field in ("generated_at", "started_at", "finished_at"):
        _parse_time(manifest.get(field), f"stage-manifest.{field}")
    if manifest.get("manifest_digest") != _digest(
        {key: value for key, value in manifest.items() if key != "manifest_digest"}
    ):
        raise DiscoveryAcceptanceError("market stage manifest digest does not match")
    if "market_evidence_template_binding" in manifest:
        raise DiscoveryAcceptanceError("consumed market template binding remains active")

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or artifacts != manifest.get("output_artifacts"):
        raise DiscoveryAcceptanceError("market stage artifact projections disagree")
    names = set(artifacts)
    if not _FINAL_ARTIFACTS <= names or not names <= _FINAL_ARTIFACTS | {_PUBLIC_RECEIPT_NAME}:
        raise DiscoveryAcceptanceError("market stage contains an unknown or missing artifact")
    public_present = _PUBLIC_RECEIPT_NAME in names
    files = manifest.get("files")
    if (
        not isinstance(files, list)
        or len(files) != len(set(files))
        or set(files) != names | {"stage-manifest.json"}
        or files[-1:] != ["stage-manifest.json"]
    ):
        raise DiscoveryAcceptanceError("market stage files do not match artifacts")
    artifact_bytes = {name: _artifact(run_dir, artifacts, name) for name in names}

    inputs = manifest.get("input_artifacts")
    if not isinstance(inputs, dict):
        raise DiscoveryAcceptanceError("market stage input_artifacts are missing")
    if not {"plan.json", "manifest.json", "prior-stage-manifest.json"} <= set(inputs):
        raise DiscoveryAcceptanceError("market stage required input descriptors are missing")
    for name, descriptor in inputs.items():
        if not isinstance(descriptor, dict):
            raise DiscoveryAcceptanceError(f"input artifact {name} is invalid")
        if name not in names and name not in _PATHLESS_INPUTS:
            raise DiscoveryAcceptanceError(f"unknown input artifact: {name}")
        if "path" not in descriptor:
            _require_sha(descriptor.get("sha256"), f"input artifact {name}.sha256")
            if isinstance(descriptor.get("size"), bool) or not isinstance(descriptor.get("size"), int):
                raise DiscoveryAcceptanceError(f"input artifact {name}.size is invalid")
            expected_keys = (
                {"scope", "format", "size", "sha256"}
                if name == "manual-input"
                else {"scope", "mime", "size", "sha256"}
            )
            if set(descriptor) != expected_keys:
                raise DiscoveryAcceptanceError(f"input artifact {name} descriptor keys are invalid")
            continue
        path = descriptor.get("path")
        if (
            not isinstance(path, str)
            or path != name
            or Path(path).is_absolute()
            or ".." in Path(path).parts
            or name not in artifacts
            or descriptor != artifacts[name]
        ):
            raise DiscoveryAcceptanceError(f"input artifact {name} is not a local matching projection")
        _artifact(run_dir, artifacts, name)

    prior = manifest.get("prior_stage")
    if (
        not isinstance(prior, dict)
        or prior.get("stage") != "market_gate_rules"
        or prior.get("state") != "waiting_for_market_evidence"
        or prior.get("waiting_for") != "market_evidence"
        or prior.get("required_next_steps") != ["market_evidence"]
    ):
        raise DiscoveryAcceptanceError("market-stage prior rules lineage is invalid")
    _require_sha(prior.get("manifest_digest"), "prior_stage.manifest_digest")
    if set(prior.get("artifacts", {})) != names - {MARKET_EVIDENCE_RECEIPT_NAME, MARKET_GATE_NAME}:
        raise DiscoveryAcceptanceError("prior rules artifact lineage is incomplete")
    if prior.get("artifacts") != prior.get("output_artifacts"):
        raise DiscoveryAcceptanceError("prior rules artifact projections disagree")
    prior_files = prior.get("files")
    if (
        not isinstance(prior_files, list)
        or len(prior_files) != len(set(prior_files))
        or set(prior_files) != set(prior["artifacts"])
    ):
        raise DiscoveryAcceptanceError("prior rules file projection is invalid")
    if not isinstance(prior.get("input_artifacts"), dict):
        raise DiscoveryAcceptanceError("prior rules input artifact projection is missing")
    for name in prior["artifacts"]:
        if prior["artifacts"][name] != artifacts.get(name):
            raise DiscoveryAcceptanceError(f"prior rules artifact descriptor is inconsistent: {name}")
    rules_binding = prior.get("market_evidence_template_binding")
    if (
        not isinstance(rules_binding, dict)
        or set(rules_binding) != {"schema_version", "sha256", "basis"}
        or rules_binding.get("schema_version") != MARKET_EVIDENCE_TEMPLATE_SCHEMA
        or rules_binding.get("basis") != MARKET_PROJECTION_BASIS
    ):
        raise DiscoveryAcceptanceError("prior rules market template binding is invalid")
    _require_sha(rules_binding.get("sha256"), "prior rules market template binding.sha256")
    if prior.get("projection_digest") != rules_binding.get("sha256"):
        raise DiscoveryAcceptanceError("prior rules projection digest is inconsistent")
    if prior.get("rules_digest") != manifest.get("rules_digest"):
        raise DiscoveryAcceptanceError("prior rules digest is inconsistent")
    if prior.get("market_gate_rules") != manifest.get("market_gate_rules"):
        raise DiscoveryAcceptanceError("prior rules metadata is inconsistent")
    _validate_historical_projection(
        prior,
        artifacts,
        expected_artifacts=names - {MARKET_EVIDENCE_RECEIPT_NAME, MARKET_GATE_NAME},
        label="prior rules",
        files_include_stage_manifest=False,
        require_files=True,
        require_inputs=True,
    )
    _validate_embedded_input_projection(
        prior["input_artifacts"], prior["artifacts"], artifacts, "prior rules"
    )
    for name in (MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME, MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME):
        if prior["artifacts"].get(name) != artifacts.get(name):
            raise DiscoveryAcceptanceError(f"prior rules artifact descriptor is not carried forward: {name}")

    try:
        raw_records, raw_bytes = _load_strict_jsonl(run_dir / "raw-discovery.jsonl")
        _validate_raw_records(raw_records, manifest["batch_id"])
    except (DiscoveryRunError, OSError, ValueError, TypeError) as exc:
        raise DiscoveryAcceptanceError(str(exc)) from exc
    candidate_value, candidate_bytes = _read_json(run_dir / "candidates.json", "candidates.json")
    try:
        candidates, relevant = _validate_reviewed_candidates(
            candidate_value, raw_records, manifest["batch_id"]
        )
    except Exception as exc:
        raise DiscoveryAcceptanceError(str(exc)) from exc
    pre_review_candidate_bytes = _rebuild_pre_review_candidate_bytes(candidate_value)
    clusters_value, clusters_bytes = _read_json(run_dir / "keyword-clusters.json", "keyword-clusters.json")
    if not isinstance(clusters_value, list) or not clusters_value:
        raise DiscoveryAcceptanceError("keyword-clusters.json is empty or invalid")
    expected_counts = {
        "input_count": len(raw_records),
        "accepted_count": len(candidates),
        "candidate_count": len(candidates),
        "duplicate_count": sum(record.get("status") == "duplicate" for record in raw_records),
        "excluded_count": sum(record.get("status") == "excluded" for record in raw_records),
        "invalid_count": sum(record.get("status") == "invalid" for record in raw_records),
        "relevant_count": len(relevant),
        "keyword_cluster_count": len(clusters_value),
        "market_gate_rules_count": 1,
        "market_evidence_count": 1,
    }
    if manifest.get("counts") != expected_counts:
        raise DiscoveryAcceptanceError("market stage counts do not match source artifacts")

    metadata = manifest.get("market_gate_rules")
    if not isinstance(metadata, dict) or set(metadata) != {
        "schema_version", "author", "registered_at", "business_model", "rules_digest"
    }:
        raise DiscoveryAcceptanceError("market gate rules metadata is invalid")
    _require_sha(metadata.get("rules_digest"), "market_gate_rules.rules_digest")
    rules_receipt_value, rules_receipt_bytes = _read_json(
        run_dir / MARKET_GATE_RULES_RECEIPT_NAME, MARKET_GATE_RULES_RECEIPT_NAME
    )
    rules_receipt_stage = copy.deepcopy(prior)
    rules_receipt_stage["batch_id"] = manifest["batch_id"]
    rules_receipt_stage["plan_digest"] = manifest["plan_digest"]
    rules_receipt_stage["prior_stage"] = copy.deepcopy(prior.get("lineage", {}))
    normalized_rules_receipt, rules_author, receipt_rules_digest = _validate_rules_receipt_projection(
        rules_receipt_value, rules_receipt_stage
    )
    if (
        receipt_rules_digest != manifest["rules_digest"]
        or metadata.get("rules_digest") != manifest["rules_digest"]
        or metadata.get("author") != rules_author
        or metadata.get("registered_at") != normalized_rules_receipt["registered_at"]
        or metadata.get("business_model") != normalized_rules_receipt["business_model"]
    ):
        raise DiscoveryAcceptanceError("rules receipt/metadata summary is inconsistent")
    rules_template, rules_template_bytes = _read_json(
        run_dir / MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME,
        MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME,
    )
    if not isinstance(rules_template, dict) or rules_template.get("rules_digest") != manifest["rules_digest"]:
        raise DiscoveryAcceptanceError("rules-stage market template archive is invalid")
    rules = _validate_rules(rules_template.get("rules"), "rules-stage market template.rules")
    if _digest(rules) != manifest["rules_digest"]:
        raise DiscoveryAcceptanceError("rules-stage template rules digest is invalid")
    template_stage = {
        "batch_id": manifest["batch_id"],
        "plan_digest": manifest["plan_digest"],
        "country": manifest["country"],
        "locale": manifest["locale"],
        "market_evidence_template_binding": prior["market_evidence_template_binding"],
    }
    expected_rules_template = _expected_rules_template(
        template_stage,
        clusters_value,
        rules,
        manifest["rules_digest"],
        metadata["registered_at"],
        metadata["business_model"],
    )
    if rules_template != expected_rules_template or rules_template_bytes != _pretty_json(expected_rules_template):
        raise DiscoveryAcceptanceError("rules-stage market template is not canonical")
    if rules_template["prior_stage_projection_digest"] != prior["market_evidence_template_binding"]["sha256"]:
        raise DiscoveryAcceptanceError("rules-stage market template binding is invalid")

    keyword_archive, keyword_archive_bytes = _read_json(
        run_dir / MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
        MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
    )
    expected_keyword_archive = {
        "schema_version": MARKET_EVIDENCE_TEMPLATE_SCHEMA,
        "receipt_kind": "market-evidence",
        "batch_id": manifest["batch_id"],
        "plan_digest": manifest["plan_digest"],
        "prior_stage_projection_digest": prior["lineage"]["market_evidence_template_binding"]["sha256"],
        "prior_stage_projection_digest_basis": MARKET_PROJECTION_BASIS,
        "country": manifest["country"],
        "locale": manifest["locale"],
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
            for cluster in clusters_value
        ],
        "instructions": (
            "Populate market evidence only through a later controlled receipt. "
            "No market metrics or pass/fail conclusion has been inferred."
        ),
    }
    if keyword_archive != expected_keyword_archive or keyword_archive_bytes != _pretty_json(expected_keyword_archive):
        raise DiscoveryAcceptanceError("keyword-stage market template archive is not canonical")

    # Revalidate the page and keyword projections before accepting the market Gate.
    keyword_context = prior.get("lineage") if isinstance(prior.get("lineage"), dict) else {}
    page_context = (
        keyword_context.get("lineage")
        if isinstance(keyword_context.get("lineage"), dict)
        else {}
    )
    page_receipt_prior = (
        page_context.get("lineage")
        if isinstance(page_context.get("lineage"), dict)
        else {}
    )
    _validate_stage_summary(
        keyword_context,
        stage="keyword_cluster",
        state="waiting_for_market_gate_rules",
        waiting_for="market_gate_rules",
        required_next_steps=["market_gate_rules"],
        label="keyword cluster lineage",
    )
    keyword_market_binding = keyword_context.get("market_evidence_template_binding")
    if (
        not isinstance(keyword_market_binding, dict)
        or set(keyword_market_binding) != {"schema_version", "sha256", "basis"}
        or keyword_market_binding.get("schema_version") != MARKET_EVIDENCE_TEMPLATE_SCHEMA
        or keyword_market_binding.get("basis") != MARKET_PROJECTION_BASIS
        or keyword_market_binding.get("sha256") != keyword_context.get("projection_digest")
    ):
        raise DiscoveryAcceptanceError("keyword cluster market template binding is invalid")
    keyword_expected_artifacts = names - {
        MARKET_EVIDENCE_RECEIPT_NAME,
        MARKET_GATE_NAME,
        MARKET_GATE_RULES_RECEIPT_NAME,
        MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME,
    }
    _validate_historical_projection(
        keyword_context,
        artifacts,
        expected_artifacts=keyword_expected_artifacts,
        label="keyword cluster",
        files_include_stage_manifest=False,
        require_files=True,
        require_inputs=True,
    )
    _validate_stage_summary(
        page_context,
        stage="page_review",
        state="waiting_for_keyword_cluster_receipt",
        waiting_for="keyword_cluster_receipt",
        required_next_steps=["keyword_cluster_receipt"],
        label="page review lineage",
    )
    page_expected_artifacts = {
        "raw-discovery.jsonl",
        "candidates.json",
        "page-review-template.json",
        "page-review-receipt.json",
        KEYWORD_CLUSTER_TEMPLATE_NAME,
    }
    if public_present:
        page_expected_artifacts.add(_PUBLIC_RECEIPT_NAME)
    _validate_historical_projection(
        page_context,
        artifacts,
        expected_artifacts=page_expected_artifacts,
        label="page review",
        files_include_stage_manifest=True,
        require_files=True,
        require_inputs=True,
    )
    page_binding = page_context.get("keyword_cluster_template_binding")
    if (
        not isinstance(page_binding, dict)
        or set(page_binding) != {"schema_version", "sha256", "basis"}
        or page_binding.get("schema_version") != KEYWORD_CLUSTER_TEMPLATE_SCHEMA
        or page_binding.get("basis") != KEYWORD_PROJECTION_BASIS
        or page_binding.get("sha256") != page_context.get("projection_digest")
    ):
        raise DiscoveryAcceptanceError("page review keyword template binding is invalid")
    _require_sha(page_context.get("manifest_digest"), "page review manifest digest")
    discover_context = page_context.get("lineage")
    _validate_stage_summary(
        discover_context if isinstance(discover_context, dict) else {},
        stage="discover",
        state="waiting_for_page_review",
        waiting_for=None,
        required_next_steps=None,
        label="discover page-review lineage",
    )
    discover_expected_artifacts = {
        "raw-discovery.jsonl",
        "candidates.json",
        "page-review-template.json",
    }
    if public_present:
        discover_expected_artifacts.add(_PUBLIC_RECEIPT_NAME)
    _validate_historical_projection(
        discover_context,
        artifacts,
        expected_artifacts=discover_expected_artifacts,
        label="discover page-review",
        pre_review_candidate_bytes=pre_review_candidate_bytes,
        files_include_stage_manifest=True,
        require_files=True,
        require_inputs=True,
    )
    page_review_binding = discover_context.get("page_review_template_binding")
    if (
        not isinstance(page_review_binding, dict)
        or set(page_review_binding) != {"schema_version", "sha256", "basis"}
        or page_review_binding.get("schema_version") != PAGE_PROJECTION_SCHEMA
        or page_review_binding.get("basis") != PAGE_PROJECTION_BASIS
        or page_review_binding.get("sha256") != discover_context.get("projection_digest")
    ):
        raise DiscoveryAcceptanceError("discover page-review template binding is invalid")
    try:
        page_template, page_template_bytes = _read_json(run_dir / "page-review-template.json", "page-review-template.json")
        _validate_page_template_projection(page_template, manifest, candidate_value, page_context)
        page_receipt, page_receipt_bytes = _read_json(run_dir / "page-review-receipt.json", "page-review-receipt.json")
        _validate_page_receipt_projection(page_receipt, manifest, candidate_value, page_receipt_prior)
        keyword_binding = page_context.get("keyword_cluster_template_binding")
        if not isinstance(keyword_binding, dict):
            raise DiscoveryAcceptanceError("keyword cluster binding is missing from prior lineage")
        keyword_manifest = copy.deepcopy(manifest)
        keyword_manifest["keyword_cluster_template_binding"] = keyword_binding
        keyword_template, keyword_template_bytes = _read_json(
            run_dir / KEYWORD_CLUSTER_TEMPLATE_NAME, KEYWORD_CLUSTER_TEMPLATE_NAME
        )
        _validate_keyword_template(
            keyword_template, keyword_manifest, candidate_value, page_context, keyword_template_bytes
        )
        page_stub = type("PageStub", (), {})()
        page_stub.manifest = {
            "batch_id": manifest["batch_id"],
            "plan_digest": manifest["plan_digest"],
            "manifest_digest": page_context["manifest_digest"],
            "country": manifest["country"],
            "locale": manifest["locale"],
        }
        page_stub.relevant_by_id = relevant
        keyword_receipt_value, keyword_receipt_bytes = _read_json(
            run_dir / "keyword-cluster-receipt.json", "keyword-cluster-receipt.json"
        )
        _, _, keyword_receipt_artifact, parsed_clusters = _validate_receipt(
            run_dir / "keyword-cluster-receipt.json", page_stub
        )
        if keyword_receipt_bytes != artifact_bytes["keyword-cluster-receipt.json"]:
            raise DiscoveryAcceptanceError("keyword-cluster receipt bytes are not the published artifact")
        expected_clusters = _build_clusters(page_stub, parsed_clusters, keyword_receipt_value)
        if clusters_value != expected_clusters or clusters_bytes != _pretty_json(expected_clusters):
            raise DiscoveryAcceptanceError("keyword-clusters are not receipt-derived")
    except DiscoveryAcceptanceError:
        raise
    except Exception as exc:
        raise DiscoveryAcceptanceError(str(exc)) from exc

    if public_present:
        public_bytes = artifact_bytes[_PUBLIC_RECEIPT_NAME]
        public_value, _ = _read_json(run_dir / _PUBLIC_RECEIPT_NAME, _PUBLIC_RECEIPT_NAME)
        public_summary = manifest.get("public_receipt_summary")
        historical_summary = prior.get("public_receipt_summary")
        if not isinstance(public_summary, dict) or public_summary != historical_summary:
            raise DiscoveryAcceptanceError("public receipt historical summary is missing or inconsistent")
        if public_summary.get("receipt_digest") != _bytes_digest(public_bytes):
            raise DiscoveryAcceptanceError("public receipt digest does not match historical summary")
        checkpoint = prior
        while isinstance(checkpoint, dict) and not (
            checkpoint.get("stage") == "discover"
            and checkpoint.get("state") == "waiting_for_source_receipt"
        ):
            checkpoint = checkpoint.get("lineage")
        if not isinstance(checkpoint, dict):
            raise DiscoveryAcceptanceError("public receipt prior lineage is missing")
        public_context = copy.deepcopy(manifest)
        public_context["prior_stage"] = copy.deepcopy(checkpoint)
        public_context["receipt"] = copy.deepcopy(public_summary)
        try:
            _validate_public_receipt_lineage(public_context, raw_records, public_value)
        except Exception as exc:
            raise DiscoveryAcceptanceError(str(exc)) from exc

    market_receipt_value, market_receipt_bytes = _read_json(
        run_dir / MARKET_EVIDENCE_RECEIPT_NAME, MARKET_EVIDENCE_RECEIPT_NAME
    )
    gate_value, gate_bytes = _read_json(run_dir / MARKET_GATE_NAME, MARKET_GATE_NAME)
    gate = gate_value
    if not isinstance(gate, dict) or set(gate) != {
        "schema_version", "batch_id", "plan_digest", "rules_digest",
        "market_evidence_receipt_digest", "evaluated_at", "checks", "outcome",
    }:
        raise DiscoveryAcceptanceError("market-gate.json keys are invalid")
    if gate.get("schema_version") != MARKET_GATE_SCHEMA or gate.get("batch_id") != manifest["batch_id"] or gate.get("plan_digest") != manifest["plan_digest"] or gate.get("rules_digest") != manifest["rules_digest"]:
        raise DiscoveryAcceptanceError("market Gate binding is invalid")
    _parse_time(gate.get("evaluated_at"), "market-gate.evaluated_at")
    if gate.get("outcome") not in {"passed", "failed"} or not isinstance(gate.get("checks"), list):
        raise DiscoveryAcceptanceError("market Gate result is invalid")
    if gate.get("market_evidence_receipt_digest") != _bytes_digest(market_receipt_bytes):
        raise DiscoveryAcceptanceError("market evidence receipt digest is inconsistent")
    market_receipt_artifact = artifacts[MARKET_EVIDENCE_RECEIPT_NAME]
    if market_receipt_artifact.get("sha256") != _bytes_digest(market_receipt_bytes):
        raise DiscoveryAcceptanceError("market evidence receipt artifact is inconsistent")
    rules_manifest = copy.deepcopy(prior)
    rules_manifest.update(
        {
            "schema_version": RUN_SCHEMA,
            "batch_id": manifest["batch_id"],
            "plan_digest": manifest["plan_digest"],
            "source_config_digest": manifest["source_config_digest"],
            "country": manifest["country"],
            "locale": manifest["locale"],
            "rules_digest": manifest["rules_digest"],
            "market_gate_rules": copy.deepcopy(metadata),
        }
    )
    rules_stage = _RulesStage(
        run_dir=run_dir,
        manifest=rules_manifest,
        manifest_bytes=b"",
        raw_bytes=raw_bytes,
        raw_records=raw_records,
        candidate_bytes=candidate_bytes,
        candidate_items=copy.deepcopy(candidate_value),
        keyword_clusters_bytes=clusters_bytes,
        keyword_clusters=copy.deepcopy(clusters_value),
        keyword_archive_bytes=keyword_archive_bytes,
        market_template_bytes=rules_template_bytes,
        rules_receipt_bytes=rules_receipt_bytes,
        public_receipt_bytes=artifact_bytes.get(_PUBLIC_RECEIPT_NAME),
    )
    try:
        recomputed_gate, recomputed_gate_bytes, _ = _validate_and_compute(
            rules_stage, market_receipt_value, market_receipt_bytes, gate["evaluated_at"]
        )
    except MarketEvidenceError as exc:
        raise DiscoveryAcceptanceError(str(exc)) from exc
    if recomputed_gate != gate or recomputed_gate_bytes != gate_bytes:
        raise DiscoveryAcceptanceError("published market-gate.json is not reproducible")
    manifest_gate = manifest.get("market_gate")
    if (
        not isinstance(manifest_gate, dict)
        or manifest_gate.get("schema_version") != MARKET_GATE_SCHEMA
        or manifest_gate.get("rules_digest") != manifest["rules_digest"]
        or manifest_gate.get("market_evidence_receipt_digest") != _bytes_digest(market_receipt_bytes)
        or manifest_gate.get("evaluated_at") != gate["evaluated_at"]
        or manifest_gate.get("outcome") != gate["outcome"]
    ):
        raise DiscoveryAcceptanceError("manifest market Gate summary is inconsistent")
    return manifest, manifest_bytes, gate, artifact_bytes


def accept_discovery(run_dir: Path, *, issued_at: str | None = None) -> DiscoveryAcceptanceResult:
    """Read and independently verify one completed market stage."""
    try:
        manifest, _, gate, artifact_bytes = _validate_final_stage(Path(run_dir))
        if issued_at is None:
            issued_at = _dt.datetime.now(_dt.timezone.utc).isoformat()
        issued = _parse_time(issued_at, "issued_at")
        descriptors = copy.deepcopy(manifest["artifacts"])
        receipt_digest = _bytes_digest(artifact_bytes[MARKET_EVIDENCE_RECEIPT_NAME])
        gate_digest = _bytes_digest(artifact_bytes[MARKET_GATE_NAME])
        checks_digest = _digest(gate["checks"])
        evidence_digest = _digest(descriptors)
        return DiscoveryAcceptanceResult(
            schema_version=ACCEPTANCE_SCHEMA,
            batch_id=manifest["batch_id"],
            plan_digest=manifest["plan_digest"],
            source_config_digest=manifest["source_config_digest"],
            market_stage_manifest_digest=manifest["manifest_digest"],
            rules_digest=manifest["rules_digest"],
            market_evidence_receipt_digest=receipt_digest,
            market_gate_digest=gate_digest,
            market_gate_evaluated_at=gate["evaluated_at"],
            issued_at=issued.isoformat(),
            outcome="accepted" if gate["outcome"] == "passed" else "rejected",
            checks_digest=checks_digest,
            evidence_artifacts_digest=evidence_digest,
            evidence_artifacts=descriptors,
            counts={
                "candidate_count": manifest["counts"]["candidate_count"],
                "keyword_cluster_count": manifest["counts"]["keyword_cluster_count"],
                "market_evidence_count": manifest["counts"]["market_evidence_count"],
                "check_count": len(gate["checks"]),
                "artifact_count": len(descriptors),
            },
        )
    except DiscoveryAcceptanceError:
        raise
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise DiscoveryAcceptanceError(str(exc)) from exc
    except Exception as exc:
        raise DiscoveryAcceptanceError(f"discovery acceptance failed: {type(exc).__name__}") from None


def write_discovery_acceptance(result: DiscoveryAcceptanceResult, output: Path) -> Path:
    """Atomically publish one acceptance receipt without overwriting."""
    target, parent = _validate_output_path(Path(output))
    try:
        parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(parent)))
    except OSError as exc:
        raise DiscoveryAcceptanceError("could not create acceptance staging directory") from exc
    try:
        staged_file = staging / target.name
        payload = (
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")
        staged_file.write_bytes(payload)
        if staged_file.read_bytes() != payload:
            raise DiscoveryAcceptanceError("acceptance staging readback does not match bytes")
        staged_value, staged_bytes = _read_json(staged_file, "discovery-acceptance.json")
        if staged_bytes != payload or staged_value != result.to_dict():
            raise DiscoveryAcceptanceError("acceptance staging JSON readback is inconsistent")
        # A hard link publishes the already-verified inode without allowing a
        # concurrent target to be overwritten.  Both paths are in the same
        # parent filesystem because staging was created below parent.
        try:
            os.link(staged_file, target)
        except FileExistsError as exc:
            raise DiscoveryAcceptanceError(
                "acceptance output appeared during atomic publish; refusing to overwrite"
            ) from exc
        staged_file.unlink()
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    shutil.rmtree(staging, ignore_errors=True)
    return target
