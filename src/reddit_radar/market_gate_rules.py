"""Controlled registration of market-gate rules before metric collection.

This module only records an author-supplied, typed rules receipt.  It does not
collect market metrics, infer thresholds, or compute a market pass/fail result.
"""

from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

from .discovery_continue import _load_jsonl, _validate_raw_records
from .discovery_public import PUBLIC_CHANNEL, PUBLIC_RECEIPT_NAME
from .discovery_run import (
    DiscoveryRunError,
    DiscoveryRunResult,
    _artifact,
    _publish,
    _validate_timezone_string,
)
from .keyword_cluster import (
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    MARKET_EVIDENCE_TEMPLATE_NAME,
    MARKET_EVIDENCE_TEMPLATE_SCHEMA,
    MARKET_PROJECTION_BASIS,
    KeywordClusterError,
    KEYWORD_CLUSTER_ID_ALGORITHM,
    _build_clusters,
    _build_market_template,
    _pretty_json,
    _read_json,
    _read_regular,
    _validate_descriptor,
    _validate_input_artifacts,
    _validate_keyword_template,
    _validate_page_receipt_projection,
    _validate_page_template_projection,
    _validate_receipt,
    _validate_reviewed_candidates,
    market_evidence_projection_digest,
)
from .page_review import PAGE_RECEIPT_NAME, PAGE_TEMPLATE_NAME, _validate_public_receipt_lineage
from .discovery_plan import _bytes_digest, _digest


MARKET_GATE_RULES_RECEIPT_SCHEMA = "market_gate_rules_receipt_v1"
MARKET_GATE_RULES_RECEIPT_NAME = "market-gate-rules-receipt.json"
MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME = "market-evidence-template.keyword-stage.json"
_RULE_KEYS = frozenset(
    {
        "min_search_volume",
        "max_kd",
        "min_cpc",
        "cpc_currency",
        "required_serp_intents",
        "metric_freshness_days",
        "keyword_scope",
        "logic",
    }
)
_RECEIPT_KEYS = frozenset(
    {
        "schema_version",
        "batch_id",
        "plan_digest",
        "prior_stage_manifest_digest",
        "author",
        "registered_at",
        "business_model",
        "rules",
    }
)
_SERP_INTENTS = frozenset(
    {"informational", "commercial", "transactional", "navigational", "local", "mixed"}
)
_CURRENT_ARTIFACTS = frozenset(
    {
        "raw-discovery.jsonl",
        "candidates.json",
        PAGE_TEMPLATE_NAME,
        PAGE_RECEIPT_NAME,
        KEYWORD_CLUSTER_TEMPLATE_NAME,
        "keyword-cluster-receipt.json",
        "keyword-clusters.json",
        MARKET_EVIDENCE_TEMPLATE_NAME,
    }
)


class MarketGateRulesError(DiscoveryRunError):
    """Raised when rules registration or its keyword-stage input is invalid."""


@dataclass(frozen=True)
class _KeywordStage:
    run_dir: Path
    manifest: dict[str, Any]
    manifest_bytes: bytes
    raw_records: list[dict[str, Any]]
    raw_bytes: bytes
    candidate_items: list[dict[str, Any]]
    candidate_bytes: bytes
    relevant_by_id: dict[str, dict[str, Any]]
    page_template_bytes: bytes
    page_receipt_bytes: bytes
    keyword_template_bytes: bytes
    keyword_receipt_bytes: bytes
    keyword_clusters_bytes: bytes
    market_template_bytes: bytes
    public_receipt_bytes: bytes | None


def _read_stage_json(path: Path, label: str) -> tuple[Any, bytes]:
    try:
        return _read_json(path, label)
    except KeywordClusterError as exc:
        raise MarketGateRulesError(str(exc)) from exc


def _read_stage_file(path: Path, label: str) -> bytes:
    try:
        return _read_regular(path, label)
    except KeywordClusterError as exc:
        raise MarketGateRulesError(str(exc)) from exc


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise MarketGateRulesError(f"{key} is duplicated in the rules receipt")
        value[key] = item
    return value


def _read_strict_json(path: Path, label: str) -> tuple[Any, bytes]:
    data = _read_stage_file(path, label)
    try:
        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except MarketGateRulesError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise MarketGateRulesError(f"{label} is not valid JSON") from exc
    return value, data


def _require_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MarketGateRulesError(f"{label} must be a non-empty string")
    return value.strip()


def _validate_sha(value: Any, label: str) -> str:
    value = _require_string(value, label)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise MarketGateRulesError(f"{label} is invalid")
    return value


def _validate_artifact(
    run_dir: Path,
    artifacts: Mapping[str, Any],
    name: str,
) -> bytes:
    data = _read_stage_file(run_dir / name, name)
    try:
        _validate_descriptor(artifacts.get(name), name=name, data=data, label=name)
    except KeywordClusterError as exc:
        raise MarketGateRulesError(str(exc)) from exc
    return data


def _finite_number(value: Any, label: str, *, minimum: float, maximum: float | None = None) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MarketGateRulesError(f"{label} must be a number")
    try:
        finite = math.isfinite(value)
    except (OverflowError, TypeError):
        finite = False
    if not finite or value < minimum or (maximum is not None and value > maximum):
        raise MarketGateRulesError(f"{label} is outside its finite bounds")


def _validate_rules_receipt(
    path: Path,
    prior: _KeywordStage,
) -> tuple[dict[str, Any], bytes, dict[str, Any], dict[str, Any], str]:
    value, data = _read_strict_json(path, "market-gate-rules receipt")
    if not isinstance(value, dict) or set(value) != _RECEIPT_KEYS:
        raise MarketGateRulesError("market-gate-rules receipt keys are invalid")
    if value.get("schema_version") != MARKET_GATE_RULES_RECEIPT_SCHEMA:
        raise MarketGateRulesError("market-gate-rules receipt schema is unsupported")
    if value.get("batch_id") != prior.manifest["batch_id"]:
        raise MarketGateRulesError("market-gate-rules receipt batch_id does not match")
    if value.get("plan_digest") != prior.manifest["plan_digest"]:
        raise MarketGateRulesError("market-gate-rules receipt plan_digest does not match")
    if value.get("prior_stage_manifest_digest") != prior.manifest["manifest_digest"]:
        raise MarketGateRulesError("market-gate-rules receipt prior-stage digest does not match")
    author = value.get("author")
    if not isinstance(author, dict) or set(author) != {"actor_type", "actor_id"}:
        raise MarketGateRulesError("market-gate-rules receipt author is invalid")
    _require_string(author.get("actor_type"), "market-gate-rules author.actor_type")
    _require_string(author.get("actor_id"), "market-gate-rules author.actor_id")
    _validate_timezone_string(value.get("registered_at"), "market-gate-rules registered_at")
    business_model = value.get("business_model")
    if not isinstance(business_model, str) or not business_model.strip() or len(business_model) > 300:
        raise MarketGateRulesError("market-gate-rules business_model is invalid")

    rules = value.get("rules")
    if not isinstance(rules, dict) or set(rules) != _RULE_KEYS:
        raise MarketGateRulesError("market-gate-rules rules keys are invalid")
    min_volume = rules["min_search_volume"]
    if isinstance(min_volume, bool) or not isinstance(min_volume, int) or min_volume < 0:
        raise MarketGateRulesError("rules.min_search_volume must be a non-negative integer")
    _finite_number(rules["max_kd"], "rules.max_kd", minimum=0, maximum=100)
    _finite_number(rules["min_cpc"], "rules.min_cpc", minimum=0)
    currency = rules["cpc_currency"]
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        raise MarketGateRulesError("rules.cpc_currency must be three uppercase ASCII letters")
    intents = rules["required_serp_intents"]
    if (
        not isinstance(intents, list)
        or not intents
        or not all(isinstance(item, str) and item in _SERP_INTENTS for item in intents)
        or len(intents) != len(set(intents))
    ):
        raise MarketGateRulesError("rules.required_serp_intents is invalid")
    freshness = rules["metric_freshness_days"]
    if isinstance(freshness, bool) or not isinstance(freshness, int) or not 1 <= freshness <= 365:
        raise MarketGateRulesError("rules.metric_freshness_days must be an integer from 1 to 365")
    if rules["keyword_scope"] != "all_exact":
        raise MarketGateRulesError("rules.keyword_scope must be all_exact")
    if rules["logic"] != "all":
        raise MarketGateRulesError("rules.logic must be all")
    rules_digest = _digest(rules)
    return (
        value,
        data,
        _artifact(MARKET_GATE_RULES_RECEIPT_NAME, data, "application/json"),
        copy.deepcopy(rules),
        rules_digest,
    )


def _validate_old_market_template(
    prior: _KeywordStage,
    clusters: list[dict[str, Any]],
) -> None:
    market_value, market_bytes = _read_stage_json(
        prior.run_dir / MARKET_EVIDENCE_TEMPLATE_NAME, MARKET_EVIDENCE_TEMPLATE_NAME
    )
    binding = prior.manifest.get("market_evidence_template_binding")
    if (
        not isinstance(binding, dict)
        or binding.get("schema_version") != MARKET_EVIDENCE_TEMPLATE_SCHEMA
        or binding.get("basis") != MARKET_PROJECTION_BASIS
        or binding.get("sha256") != market_evidence_projection_digest(prior.manifest)
    ):
        raise MarketGateRulesError("keyword-stage market template binding is invalid")
    expected = _build_market_template(SimpleNamespace(manifest=prior.manifest), prior.manifest, clusters)
    if market_bytes != expected or not isinstance(market_value, dict):
        raise MarketGateRulesError("keyword-stage market template bytes are invalid")
    if market_value.get("prior_stage_projection_digest") != binding["sha256"]:
        raise MarketGateRulesError("keyword-stage market template projection is not bound")


def _validate_keyword_stage(run_dir: Path) -> _KeywordStage:
    if run_dir.is_symlink() or not run_dir.is_dir():
        raise MarketGateRulesError("run-dir must be a regular directory")
    manifest_value, manifest_bytes = _read_stage_json(run_dir / "stage-manifest.json", "stage-manifest.json")
    if not isinstance(manifest_value, dict):
        raise MarketGateRulesError("stage-manifest.json must contain an object")
    manifest = manifest_value
    if manifest.get("schema_version") != "reddit-opportunity-radar.discovery-run/v1":
        raise MarketGateRulesError("stage manifest schema is unsupported")
    if manifest.get("stage") != "keyword_cluster":
        raise MarketGateRulesError("run-dir is not a keyword-cluster stage")
    if manifest.get("state") != "waiting_for_market_gate_rules":
        raise MarketGateRulesError("keyword stage state is invalid")
    if manifest.get("waiting_for") != "market_gate_rules" or manifest.get("required_next_steps") != ["market_gate_rules"]:
        raise MarketGateRulesError("keyword stage obligations are invalid")
    for field in ("batch_id", "plan_digest", "source_config_digest", "country", "locale"):
        _require_string(manifest.get(field), f"stage-manifest.{field}")
    _validate_sha(manifest["plan_digest"], "stage-manifest.plan_digest")
    _validate_sha(manifest["source_config_digest"], "stage-manifest.source_config_digest")
    for field in ("generated_at", "started_at", "finished_at"):
        _validate_timezone_string(manifest.get(field), f"stage-manifest.{field}")
    if manifest.get("keyword_cluster_id_algorithm") != KEYWORD_CLUSTER_ID_ALGORITHM:
        raise MarketGateRulesError("keyword cluster identity algorithm is invalid")
    if "keyword_cluster_template_binding" in manifest:
        raise MarketGateRulesError("consumed keyword-cluster binding is still active")
    if "rules_digest" in manifest or "market_gate_rules" in manifest:
        raise MarketGateRulesError("keyword stage already contains market-gate rules")
    expected_manifest_digest = _digest(
        {key: value for key, value in manifest.items() if key != "manifest_digest"}
    )
    if manifest.get("manifest_digest") != expected_manifest_digest:
        raise MarketGateRulesError("stage manifest digest does not match content")

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or artifacts != manifest.get("output_artifacts"):
        raise MarketGateRulesError("keyword-stage artifact projections disagree")
    names = set(artifacts)
    if not _CURRENT_ARTIFACTS <= names or not names <= _CURRENT_ARTIFACTS | {PUBLIC_RECEIPT_NAME}:
        raise MarketGateRulesError("keyword-stage artifacts are incomplete")
    has_public = PUBLIC_RECEIPT_NAME in names
    has_public_channel = any(
        isinstance(channel, dict) and channel.get("channel") == PUBLIC_CHANNEL
        for channel in manifest.get("channels", [])
    )
    if has_public != has_public_channel:
        raise MarketGateRulesError("public receipt and channel projection disagree")
    files = manifest.get("files")
    if (
        not isinstance(files, list)
        or len(files) != len(set(files))
        or set(files) != names | {"stage-manifest.json"}
        or files[-1:] != ["stage-manifest.json"]
    ):
        raise MarketGateRulesError("keyword-stage files do not match artifacts")
    try:
        _validate_input_artifacts(run_dir, manifest, artifacts)
    except KeywordClusterError as exc:
        raise MarketGateRulesError(str(exc)) from exc
    artifact_bytes = {name: _validate_artifact(run_dir, artifacts, name) for name in names}

    try:
        raw_records, raw_bytes = _load_jsonl(run_dir / "raw-discovery.jsonl")
    except (DiscoveryRunError, OSError, ValueError) as exc:
        raise MarketGateRulesError(str(exc)) from exc
    try:
        raw_counts = _validate_raw_records(raw_records, manifest["batch_id"])
    except (DiscoveryRunError, KeyError, TypeError) as exc:
        raise MarketGateRulesError(str(exc)) from exc
    candidate_value, candidate_bytes = _read_stage_json(run_dir / "candidates.json", "candidates.json")
    try:
        candidates, relevant = _validate_reviewed_candidates(
            candidate_value, raw_records, manifest["batch_id"]
        )
    except (KeywordClusterError, KeyError, TypeError) as exc:
        raise MarketGateRulesError(str(exc)) from exc
    clusters_value, clusters_bytes = _read_stage_json(run_dir / "keyword-clusters.json", "keyword-clusters.json")
    if not isinstance(clusters_value, list) or not clusters_value:
        raise MarketGateRulesError("keyword-clusters.json must be a non-empty array")
    expected_counts = {
        "input_count": len(raw_records),
        "accepted_count": len(candidates),
        "candidate_count": len(candidates),
        "duplicate_count": raw_counts["duplicate"],
        "excluded_count": raw_counts["excluded"],
        "invalid_count": raw_counts["invalid"],
        "relevant_count": len(relevant),
        "keyword_cluster_count": len(clusters_value),
    }
    if manifest.get("counts") != expected_counts:
        raise MarketGateRulesError("keyword-stage counts do not match artifacts")
    review = manifest.get("review")
    if (
        not isinstance(review, dict)
        or review.get("candidate_count") != len(candidates)
        or review.get("relevant_count") != len(relevant)
    ):
        raise MarketGateRulesError("keyword-stage review summary does not match candidates")

    prior_stage = manifest.get("prior_stage")
    if (
        not isinstance(prior_stage, dict)
        or prior_stage.get("stage") != "page_review"
        or prior_stage.get("state") != "waiting_for_keyword_cluster_receipt"
        or prior_stage.get("required_next_steps") != ["keyword_cluster_receipt"]
        or prior_stage.get("manifest_digest") is None
    ):
        raise MarketGateRulesError("keyword-stage prior lineage is invalid")
    keyword_binding = prior_stage.get("keyword_cluster_template_binding")
    if (
        not isinstance(keyword_binding, dict)
        or keyword_binding.get("sha256") != prior_stage.get("projection_digest")
    ):
        raise MarketGateRulesError("keyword-stage consumed template binding is invalid")
    if not isinstance(prior_stage.get("artifacts"), dict) or not set(prior_stage["artifacts"]) <= names:
        raise MarketGateRulesError("keyword-stage prior artifacts are not carried forward")
    page_template_bytes = artifact_bytes[PAGE_TEMPLATE_NAME]
    page_receipt_bytes = artifact_bytes[PAGE_RECEIPT_NAME]
    keyword_template_bytes = artifact_bytes[KEYWORD_CLUSTER_TEMPLATE_NAME]
    keyword_receipt_bytes = artifact_bytes["keyword-cluster-receipt.json"]
    market_template_bytes = artifact_bytes[MARKET_EVIDENCE_TEMPLATE_NAME]
    public_receipt_bytes = artifact_bytes.get(PUBLIC_RECEIPT_NAME)

    page_template_value, _ = _read_stage_json(run_dir / PAGE_TEMPLATE_NAME, PAGE_TEMPLATE_NAME)
    try:
        _validate_page_template_projection(page_template_value, manifest, candidate_value, prior_stage)
    except (KeywordClusterError, KeyError, TypeError) as exc:
        raise MarketGateRulesError(str(exc)) from exc
    page_receipt_value, _ = _read_stage_json(run_dir / PAGE_RECEIPT_NAME, PAGE_RECEIPT_NAME)
    try:
        page_receipt_prior = prior_stage.get("lineage")
        if not isinstance(page_receipt_prior, dict):
            raise MarketGateRulesError("page-review receipt lineage is incomplete")
        _validate_page_receipt_projection(
            page_receipt_value, manifest, candidate_value, page_receipt_prior
        )
    except (KeywordClusterError, KeyError, TypeError) as exc:
        raise MarketGateRulesError(str(exc)) from exc

    keyword_template_manifest = copy.deepcopy(manifest)
    keyword_template_manifest["keyword_cluster_template_binding"] = keyword_binding
    keyword_template_value, _ = _read_stage_json(
        run_dir / KEYWORD_CLUSTER_TEMPLATE_NAME, KEYWORD_CLUSTER_TEMPLATE_NAME
    )
    try:
        _validate_keyword_template(
            keyword_template_value,
            keyword_template_manifest,
            candidate_value,
            prior_stage,
            keyword_template_bytes,
        )
    except (KeywordClusterError, KeyError, TypeError) as exc:
        raise MarketGateRulesError(str(exc)) from exc

    page_stub = SimpleNamespace(
        manifest={
            "batch_id": manifest["batch_id"],
            "plan_digest": manifest["plan_digest"],
            "manifest_digest": prior_stage["manifest_digest"],
            "country": manifest["country"],
            "locale": manifest["locale"],
        },
        relevant_by_id=relevant,
    )
    try:
        keyword_receipt_value, _, keyword_receipt_artifact, parsed_clusters = _validate_receipt(
            run_dir / "keyword-cluster-receipt.json", page_stub
        )
    except (KeywordClusterError, KeyError, TypeError) as exc:
        raise MarketGateRulesError(str(exc)) from exc
    if keyword_receipt_artifact != artifacts["keyword-cluster-receipt.json"]:
        raise MarketGateRulesError("keyword-cluster receipt descriptor is invalid")
    receipt_summary = manifest.get("receipt")
    if (
        not isinstance(receipt_summary, dict)
        or receipt_summary.get("schema_version") != keyword_receipt_value["schema_version"]
        or receipt_summary.get("author") != keyword_receipt_value["author"]
        or receipt_summary.get("generated_at") != keyword_receipt_value["generated_at"]
    ):
        raise MarketGateRulesError("keyword-stage receipt summary does not match its receipt artifact")
    try:
        expected_clusters = _build_clusters(page_stub, parsed_clusters, keyword_receipt_value)
    except (KeyError, TypeError) as exc:
        raise MarketGateRulesError(str(exc)) from exc
    if clusters_value != expected_clusters or clusters_bytes != _pretty_json(expected_clusters):
        raise MarketGateRulesError("keyword-clusters projection is not receipt-derived")
    stage_context = SimpleNamespace(run_dir=run_dir, manifest=manifest)
    _validate_old_market_template(stage_context, expected_clusters)

    if public_receipt_bytes is not None:
        public_value, _ = _read_stage_json(run_dir / PUBLIC_RECEIPT_NAME, PUBLIC_RECEIPT_NAME)
        public_context = copy.deepcopy(manifest)
        public_checkpoint = prior_stage.get("lineage")
        if not isinstance(public_checkpoint, dict) or not public_checkpoint:
            raise MarketGateRulesError("public receipt lineage is incomplete")
        public_context["prior_stage"] = copy.deepcopy(public_checkpoint.get("lineage", {}))
        if not isinstance(public_context["prior_stage"], dict) or not public_context["prior_stage"]:
            raise MarketGateRulesError("public receipt prior-stage lineage is incomplete")
        if isinstance(public_value, dict):
            public_context["receipt"] = {
                "schema_version": public_value.get("schema_version"),
                "provider": public_value.get("provider"),
                "actor": public_value.get("actor"),
                "observed_at": public_value.get("observed_at"),
            }
        try:
            _validate_public_receipt_lineage(public_context, raw_records, public_value)
        except (DiscoveryRunError, KeyError, TypeError) as exc:
            raise MarketGateRulesError(str(exc)) from exc

    return _KeywordStage(
        run_dir=run_dir,
        manifest=manifest,
        manifest_bytes=manifest_bytes,
        raw_records=raw_records,
        raw_bytes=raw_bytes,
        candidate_items=copy.deepcopy(candidate_value),
        candidate_bytes=candidate_bytes,
        relevant_by_id=relevant,
        page_template_bytes=page_template_bytes,
        page_receipt_bytes=page_receipt_bytes,
        keyword_template_bytes=keyword_template_bytes,
        keyword_receipt_bytes=keyword_receipt_bytes,
        keyword_clusters_bytes=clusters_bytes,
        market_template_bytes=market_template_bytes,
        public_receipt_bytes=public_receipt_bytes,
    )


def _registered_market_template(
    prior: _KeywordStage,
    manifest: Mapping[str, Any],
    clusters: list[dict[str, Any]],
    rules: Mapping[str, Any],
    rules_digest: str,
    registered_at: str,
    business_model: str,
) -> bytes:
    projection_digest = market_evidence_projection_digest(manifest)
    return _pretty_json(
        {
            "schema_version": MARKET_EVIDENCE_TEMPLATE_SCHEMA,
            "receipt_kind": "market-evidence",
            "batch_id": prior.manifest["batch_id"],
            "plan_digest": prior.manifest["plan_digest"],
            "prior_stage_projection_digest": projection_digest,
            "prior_stage_projection_digest_basis": MARKET_PROJECTION_BASIS,
            "rules_digest": rules_digest,
            "registered_at": registered_at,
            "business_model": business_model,
            "rules": copy.deepcopy(dict(rules)),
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
                "No market metrics or pass/fail conclusion has been inferred. "
                "Every later observed_at must be on or after registered_at."
            ),
        }
    )


def continue_market_gate_rules(run_dir: Path, receipt: Path, output_dir: Path) -> DiscoveryRunResult:
    """Register typed market rules and publish the market-evidence checkpoint."""
    try:
        prior = _validate_keyword_stage(Path(run_dir))
        receipt_value, receipt_bytes, receipt_artifact, rules, rules_digest = _validate_rules_receipt(
            Path(receipt), prior
        )
        public_receipt_summary = None
        if prior.public_receipt_bytes is not None:
            public_value, _ = _read_stage_json(
                prior.run_dir / PUBLIC_RECEIPT_NAME, PUBLIC_RECEIPT_NAME
            )
            if not isinstance(public_value, dict):
                raise MarketGateRulesError("public receipt summary source is invalid")
            public_receipt_summary = {
                "schema_version": public_value.get("schema_version"),
                "provider": public_value.get("provider"),
                "actor": copy.deepcopy(public_value.get("actor")),
                "observed_at": public_value.get("observed_at"),
                "receipt_digest": _bytes_digest(prior.public_receipt_bytes),
            }
        author = copy.deepcopy(receipt_value["author"])
        registered_at = receipt_value["registered_at"]
        business_model = receipt_value["business_model"]
        old_binding = copy.deepcopy(prior.manifest["market_evidence_template_binding"])
        archived_market_artifact = _artifact(
            MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
            prior.market_template_bytes,
            "application/json",
        )
        prior_stage_artifacts = copy.deepcopy(prior.manifest["artifacts"])
        prior_stage_artifacts.pop(MARKET_EVIDENCE_TEMPLATE_NAME, None)
        prior_stage_artifacts[MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME] = copy.deepcopy(
            archived_market_artifact
        )
        prior_stage_output_artifacts = copy.deepcopy(prior_stage_artifacts)
        prior_stage_input_artifacts = copy.deepcopy(prior.manifest.get("input_artifacts", {}))
        prior_stage_input_artifacts.pop(MARKET_EVIDENCE_TEMPLATE_NAME, None)
        prior_stage_input_artifacts[MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME] = copy.deepcopy(
            archived_market_artifact
        )
        prior_stage_files = [
            MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME
            if name == MARKET_EVIDENCE_TEMPLATE_NAME
            else name
            for name in prior.manifest["files"]
            if name != "stage-manifest.json"
        ]
        prior_stage = {
            "stage": prior.manifest["stage"],
            "state": prior.manifest["state"],
            "waiting_for": prior.manifest["waiting_for"],
            "required_next_steps": copy.deepcopy(prior.manifest["required_next_steps"]),
            "manifest_digest": prior.manifest["manifest_digest"],
            "projection_digest": old_binding["sha256"],
            "input_artifacts": prior_stage_input_artifacts,
            "artifacts": prior_stage_artifacts,
            "output_artifacts": prior_stage_output_artifacts,
            "files": prior_stage_files,
            "market_evidence_template_binding": old_binding,
            "lineage": copy.deepcopy(prior.manifest.get("prior_stage", {})),
        }
        if public_receipt_summary is not None:
            prior_stage["public_receipt_summary"] = copy.deepcopy(public_receipt_summary)
        manifest = copy.deepcopy(prior.manifest)
        manifest.pop("market_evidence_template_binding", None)
        manifest.update(
            {
                "stage": "market_gate_rules",
                "state": "waiting_for_market_evidence",
                "waiting_for": "market_evidence",
                "required_next_steps": ["market_evidence"],
                "generated_at": registered_at,
                "started_at": registered_at,
                "finished_at": registered_at,
                "counts": {**prior.manifest["counts"], "market_gate_rules_count": 1},
                "rules_digest": rules_digest,
                "market_gate_rules": {
                    "schema_version": MARKET_GATE_RULES_RECEIPT_SCHEMA,
                    "author": author,
                    "registered_at": registered_at,
                    "business_model": business_model,
                    "rules_digest": rules_digest,
                },
                "adapter_versions": {
                    **copy.deepcopy(prior.manifest.get("adapter_versions", {})),
                    "market-gate-rules-receipt": "MarketGateRulesReceipt/v1",
                },
                "receipt": {
                    "schema_version": MARKET_GATE_RULES_RECEIPT_SCHEMA,
                    "author": author,
                    "registered_at": registered_at,
                    "business_model": business_model,
                },
                "prior_stage": prior_stage,
                "limitations": [
                    *prior.manifest.get("limitations", []),
                    "market gate rules were registered before metrics; no market evidence or pass/fail result was computed",
                ],
            }
        )
        if public_receipt_summary is not None:
            manifest["public_receipt_summary"] = public_receipt_summary
        output_artifacts = {
            **copy.deepcopy(prior.manifest["artifacts"]),
            MARKET_GATE_RULES_RECEIPT_NAME: receipt_artifact,
        }
        output_artifacts.pop(MARKET_EVIDENCE_TEMPLATE_NAME, None)
        output_artifacts[MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME] = copy.deepcopy(
            archived_market_artifact
        )
        manifest["artifacts"] = output_artifacts
        manifest["output_artifacts"] = copy.deepcopy(output_artifacts)
        manifest["files"] = [
            MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME
            if name == MARKET_EVIDENCE_TEMPLATE_NAME
            else name
            for name in prior.manifest["files"]
            if name != "stage-manifest.json"
        ]
        if MARKET_EVIDENCE_TEMPLATE_NAME not in manifest["files"]:
            manifest["files"].append(MARKET_EVIDENCE_TEMPLATE_NAME)
        manifest["files"].append(MARKET_GATE_RULES_RECEIPT_NAME)
        manifest["files"].append("stage-manifest.json")
        manifest["input_artifacts"] = copy.deepcopy(prior.manifest.get("input_artifacts", {}))
        manifest["input_artifacts"].pop(MARKET_EVIDENCE_TEMPLATE_NAME, None)
        manifest["input_artifacts"][MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME] = copy.deepcopy(
            archived_market_artifact
        )
        manifest["input_artifacts"]["prior-stage-manifest.json"] = {
            "scope": "prior keyword-cluster stage-manifest.json",
            "mime": "application/json",
            "size": len(prior.manifest_bytes),
            "sha256": _bytes_digest(prior.manifest_bytes),
        }
        manifest["input_artifacts"][MARKET_EVIDENCE_TEMPLATE_NAME] = copy.deepcopy(
            prior.manifest["artifacts"][MARKET_EVIDENCE_TEMPLATE_NAME]
        )
        manifest["input_artifacts"][MARKET_GATE_RULES_RECEIPT_NAME] = copy.deepcopy(receipt_artifact)
        market_template_bytes = _registered_market_template(
            prior,
            manifest,
            json.loads(prior.keyword_clusters_bytes.decode("utf-8")),
            rules,
            rules_digest,
            registered_at,
            business_model,
        )
        market_artifact = _artifact(MARKET_EVIDENCE_TEMPLATE_NAME, market_template_bytes, "application/json")
        manifest["artifacts"][MARKET_EVIDENCE_TEMPLATE_NAME] = market_artifact
        manifest["output_artifacts"][MARKET_EVIDENCE_TEMPLATE_NAME] = copy.deepcopy(market_artifact)
        manifest["input_artifacts"][MARKET_EVIDENCE_TEMPLATE_NAME] = copy.deepcopy(market_artifact)
        manifest["market_evidence_template_binding"] = {
            "schema_version": MARKET_EVIDENCE_TEMPLATE_SCHEMA,
            "sha256": market_evidence_projection_digest(manifest),
            "basis": MARKET_PROJECTION_BASIS,
        }
        manifest.pop("manifest_digest", None)
        manifest["manifest_digest"] = _digest(manifest)
        _publish(
            Path(output_dir),
            raw_bytes=prior.raw_bytes,
            candidate_bytes=prior.candidate_bytes,
            receipt_bytes=prior.public_receipt_bytes,
            page_review_template_bytes=prior.page_template_bytes,
            page_review_receipt_bytes=prior.page_receipt_bytes,
            keyword_cluster_template_bytes=prior.keyword_template_bytes,
            keyword_cluster_receipt_bytes=prior.keyword_receipt_bytes,
            keyword_clusters_bytes=prior.keyword_clusters_bytes,
            market_gate_rules_receipt_bytes=receipt_bytes,
            market_evidence_keyword_stage_archive_bytes=prior.market_template_bytes,
            market_evidence_template_bytes=market_template_bytes,
            manifest=manifest,
        )
        return DiscoveryRunResult(output_dir=Path(output_dir), stage_manifest=manifest)
    except MarketGateRulesError:
        raise
    except (DiscoveryRunError, KeywordClusterError, OSError, ValueError, KeyError, TypeError) as exc:
        raise MarketGateRulesError(str(exc)) from exc
    except Exception as exc:
        raise MarketGateRulesError(f"market-gate-rules continuation failed: {type(exc).__name__}") from None
