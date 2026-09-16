"""Controlled market-evidence import and deterministic market Gate.

The module is deliberately receipt-first.  It does not contact a provider and
it never trusts a receipt's computed status.  The only public seam is
``continue_market_evidence``; validation, calculation, and publication remain
inside this module so a CLI cannot accidentally bypass one of the gates.
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .discovery_plan import _bytes_digest, _digest
from .discovery_run import (
    DiscoveryRunError,
    DiscoveryRunResult,
    _artifact,
    _publish,
)
from .keyword_cluster import (
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    MARKET_EVIDENCE_TEMPLATE_NAME,
    MARKET_EVIDENCE_TEMPLATE_SCHEMA,
    MARKET_PROJECTION_BASIS,
    _build_clusters,
    _validate_descriptor,
    _validate_keyword_template,
    _validate_page_receipt_projection,
    _validate_page_template_projection,
    _validate_receipt,
    _validate_reviewed_candidates,
    market_evidence_projection_digest,
)
from .metric_value import (
    UNAVAILABLE_REASON_KEY,
    MetricValue,
    MetricValueError,
    parse_metric_value,
    satisfies,
)
from .market_gate_rules import (
    MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
    MARKET_GATE_RULES_RECEIPT_NAME,
    MARKET_GATE_RULES_RECEIPT_SCHEMA,
)
from .discovery_continue import _load_jsonl, _validate_raw_records
from .page_review import _validate_public_receipt_lineage


MARKET_EVIDENCE_RECEIPT_SCHEMA = "market_evidence_receipt_v1"
MARKET_EVIDENCE_RECEIPT_NAME = "market-evidence-receipt.json"
MARKET_GATE_SCHEMA = "market_gate_v1"
MARKET_GATE_NAME = "market-gate.json"
MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME = "market-evidence-template.rules-stage.json"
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
_SERP_INTENTS = frozenset(
    {"informational", "commercial", "transactional", "navigational", "local", "mixed"}
)
_DEVICES = frozenset({"all", "desktop", "mobile"})
_RECEIPT_KEYS = frozenset(
    {
        "schema_version",
        "batch_id",
        "plan_digest",
        "prior_stage_manifest_digest",
        "rules_digest",
        "author",
        "items",
    }
)
_ITEM_KEYS = frozenset(
    {"cluster_id", "exact_keyword", "search_volume", "keyword_difficulty", "cpc", "serp"}
)
_VOLUME_KEYS = frozenset({"value", "provider", "country", "device", "observed_at"})
_KD_KEYS = _VOLUME_KEYS
_CPC_KEYS = frozenset({"value", "currency", "provider", "country", "device", "observed_at"})
_SERP_KEYS = frozenset(
    {
        "intent",
        "provider",
        "country",
        "locale",
        "device",
        "observed_at",
        "reviewer",
        "ads_visible",
        "commercial_result_count",
        "result_summary",
        "counterevidence",
    }
)
_ACTOR_KEYS = frozenset({"actor_type", "actor_id"})
_RULES_STAGE_ARTIFACTS = {
    "raw-discovery.jsonl",
    "candidates.json",
    "page-review-template.json",
    "page-review-receipt.json",
    "keyword-cluster-template.json",
    "keyword-cluster-receipt.json",
    "keyword-clusters.json",
    MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
    MARKET_EVIDENCE_TEMPLATE_NAME,
    MARKET_GATE_RULES_RECEIPT_NAME,
}


class MarketEvidenceError(DiscoveryRunError):
    """Raised when a market evidence receipt or rules-stage projection is invalid."""


@dataclass(frozen=True)
class _RulesStage:
    run_dir: Path
    manifest: dict[str, Any]
    manifest_bytes: bytes
    raw_bytes: bytes
    raw_records: list[dict[str, Any]]
    candidate_bytes: bytes
    candidate_items: list[dict[str, Any]]
    keyword_clusters_bytes: bytes
    keyword_clusters: list[dict[str, Any]]
    keyword_archive_bytes: bytes
    market_template_bytes: bytes
    rules_receipt_bytes: bytes
    public_receipt_bytes: bytes | None


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise MarketEvidenceError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_nonfinite(value: str) -> None:
    raise MarketEvidenceError(f"non-finite JSON number is not allowed: {value}")


def _read_regular(path: Path, label: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise MarketEvidenceError(f"{label} must be a regular file")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise MarketEvidenceError(f"could not read {label}") from exc


def _read_strict_json(path: Path, label: str) -> tuple[Any, bytes]:
    data = _read_regular(path, label)
    try:
        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nonfinite,
        )
    except MarketEvidenceError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise MarketEvidenceError(f"{label} is not valid strict JSON") from exc
    return value, data


def _require_text(value: Any, label: str, *, maximum: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise MarketEvidenceError(f"{label} must be non-empty text of at most {maximum} characters")
    if any(ord(character) < 32 and character not in "\t" for character in value):
        raise MarketEvidenceError(f"{label} contains control characters")
    return value.strip()


def _require_sha(value: Any, label: str) -> str:
    value = _require_text(value, label, maximum=71)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise MarketEvidenceError(f"{label} is not a sha256 digest")
    return value


def _parse_time(value: Any, label: str) -> _dt.datetime:
    if not isinstance(value, str) or not value.strip():
        raise MarketEvidenceError(f"{label} must be timezone-aware ISO-8601")
    text = value.strip()
    try:
        parsed = _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MarketEvidenceError(f"{label} is not valid ISO-8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MarketEvidenceError(f"{label} must include a timezone")
    return parsed


def _actor(value: Any, label: str) -> dict[str, str]:
    if not isinstance(value, dict) or set(value) != _ACTOR_KEYS:
        raise MarketEvidenceError(f"{label} must contain actor_type and actor_id only")
    return {
        "actor_type": _require_text(value.get("actor_type"), f"{label}.actor_type"),
        "actor_id": _require_text(value.get("actor_id"), f"{label}.actor_id"),
    }


def _finite(value: Any, label: str, *, minimum: float, maximum: float | None = None) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MarketEvidenceError(f"{label} must be numeric")
    if not math.isfinite(value) or value < minimum or (maximum is not None and value > maximum):
        raise MarketEvidenceError(f"{label} is outside finite bounds")


def _validate_rules(rules: Any, label: str = "rules") -> dict[str, Any]:
    if not isinstance(rules, dict) or set(rules) != _RULE_KEYS:
        raise MarketEvidenceError(f"{label} keys are invalid")
    if (
        isinstance(rules["min_search_volume"], bool)
        or not isinstance(rules["min_search_volume"], int)
        or rules["min_search_volume"] < 0
    ):
        raise MarketEvidenceError(f"{label}.min_search_volume is invalid")
    _finite(rules["max_kd"], f"{label}.max_kd", minimum=0, maximum=100)
    _finite(rules["min_cpc"], f"{label}.min_cpc", minimum=0)
    if not isinstance(rules["cpc_currency"], str) or not re.fullmatch(
        r"[A-Z]{3}", rules["cpc_currency"]
    ):
        raise MarketEvidenceError(f"{label}.cpc_currency is invalid")
    intents = rules["required_serp_intents"]
    if (
        not isinstance(intents, list)
        or not intents
        or len(intents) != len(set(intents))
        or not all(isinstance(item, str) and item in _SERP_INTENTS for item in intents)
    ):
        raise MarketEvidenceError(f"{label}.required_serp_intents is invalid")
    if (
        isinstance(rules["metric_freshness_days"], bool)
        or not isinstance(rules["metric_freshness_days"], int)
        or not 1 <= rules["metric_freshness_days"] <= 365
    ):
        raise MarketEvidenceError(f"{label}.metric_freshness_days is invalid")
    if rules["keyword_scope"] != "all_exact" or rules["logic"] != "all":
        raise MarketEvidenceError(f"{label}.scope or logic is invalid")
    return copy.deepcopy(rules)


def _artifact_matches(run_dir: Path, artifacts: Mapping[str, Any], name: str) -> bytes:
    data = _read_regular(run_dir / name, name)
    try:
        _validate_descriptor(artifacts.get(name), name=name, data=data, label=name)
    except Exception as exc:
        if isinstance(exc, MarketEvidenceError):
            raise
        raise MarketEvidenceError(str(exc)) from exc
    return data


def _validate_local_descriptors(
    run_dir: Path, manifest: Mapping[str, Any], artifacts: Mapping[str, Any]
) -> None:
    if not isinstance(artifacts, dict) or artifacts != manifest.get("output_artifacts"):
        raise MarketEvidenceError("rules-stage artifact projections disagree")
    for name in artifacts:
        _artifact_matches(run_dir, artifacts, name)
    inputs = manifest.get("input_artifacts")
    if not isinstance(inputs, dict):
        raise MarketEvidenceError("rules-stage input_artifacts are missing")
    for name, descriptor in inputs.items():
        if not isinstance(descriptor, dict):
            raise MarketEvidenceError(f"input artifact {name} is invalid")
        if "path" not in descriptor:
            continue
        path = descriptor.get("path")
        if (
            not isinstance(path, str)
            or Path(path).is_absolute()
            or ".." in Path(path).parts
            or path != name
            or name not in artifacts
        ):
            raise MarketEvidenceError(f"input artifact {name} path is invalid")
        data = _read_regular(run_dir / path, f"input artifact {name}")
        if descriptor != artifacts[name] or descriptor.get("size") != len(data) or descriptor.get("sha256") != _bytes_digest(data):
            raise MarketEvidenceError(f"input artifact {name} does not match the local projection")


def _validate_rules_receipt_projection(
    value: Any, stage: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], str]:
    if not isinstance(value, dict) or set(value) != {
        "schema_version", "batch_id", "plan_digest", "prior_stage_manifest_digest",
        "author", "registered_at", "business_model", "rules",
    }:
        raise MarketEvidenceError("market-gate-rules receipt projection is invalid")
    if value["schema_version"] != MARKET_GATE_RULES_RECEIPT_SCHEMA:
        raise MarketEvidenceError("market-gate-rules receipt schema is invalid")
    if value["batch_id"] != stage["batch_id"] or value["plan_digest"] != stage["plan_digest"]:
        raise MarketEvidenceError("market-gate-rules receipt is not bound to this stage")
    prior = stage.get("prior_stage")
    if not isinstance(prior, dict) or value["prior_stage_manifest_digest"] != prior.get("manifest_digest"):
        raise MarketEvidenceError("market-gate-rules receipt prior digest is invalid")
    author = _actor(value["author"], "market-gate-rules receipt.author")
    registered_at_text = _require_text(
        value["registered_at"], "market-gate-rules receipt.registered_at", maximum=80
    )
    _parse_time(registered_at_text, "market-gate-rules receipt.registered_at")
    business_model = _require_text(value["business_model"], "market-gate-rules receipt.business_model", maximum=300)
    rules = _validate_rules(value["rules"], "market-gate-rules receipt.rules")
    rules_digest = _digest(rules)
    return {
        **value,
        "author": author,
        "registered_at": registered_at_text,
        "business_model": business_model,
        "rules": rules,
    }, {"actor_type": author["actor_type"], "actor_id": author["actor_id"]}, rules_digest


def _expected_rules_template(
    stage: Mapping[str, Any], clusters: list[dict[str, Any]], rules: Mapping[str, Any],
    rules_digest: str, registered_at: str, business_model: str,
) -> dict[str, Any]:
    return {
        "schema_version": MARKET_EVIDENCE_TEMPLATE_SCHEMA,
        "receipt_kind": "market-evidence",
        "batch_id": stage["batch_id"],
        "plan_digest": stage["plan_digest"],
        "prior_stage_projection_digest": stage["market_evidence_template_binding"]["sha256"],
        "prior_stage_projection_digest_basis": MARKET_PROJECTION_BASIS,
        "rules_digest": rules_digest,
        "registered_at": registered_at,
        "business_model": business_model,
        "rules": copy.deepcopy(dict(rules)),
        "country": stage["country"],
        "locale": stage["locale"],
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


def _validate_market_template(
    stage: Mapping[str, Any], value: Any, data: bytes, clusters: list[dict[str, Any]],
    rules: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    expected = _expected_rules_template(
        stage,
        clusters,
        rules,
        stage["rules_digest"],
        stage["market_gate_rules"]["registered_at"],
        stage["market_gate_rules"]["business_model"],
    )
    if value != expected or data != (
        json.dumps(expected, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8"):
        raise MarketEvidenceError("rules-stage market-evidence-template is not canonical")
    binding = stage.get("market_evidence_template_binding")
    if not isinstance(binding, dict) or binding.get("sha256") != market_evidence_projection_digest(stage):
        raise MarketEvidenceError("rules-stage market template binding is invalid")
    if value["prior_stage_projection_digest"] != binding["sha256"]:
        raise MarketEvidenceError("rules-stage market template projection is not bound")
    _parse_time(value["registered_at"], "market template.registered_at")
    return value, binding


def _validate_rules_stage(run_dir: Path) -> _RulesStage:
    run_dir = Path(run_dir)
    if run_dir.is_symlink() or not run_dir.is_dir():
        raise MarketEvidenceError("run-dir must be a regular directory")
    manifest_value, manifest_bytes = _read_strict_json(run_dir / "stage-manifest.json", "stage-manifest.json")
    if not isinstance(manifest_value, dict):
        raise MarketEvidenceError("stage-manifest must be an object")
    manifest = manifest_value
    if manifest.get("schema_version") != "reddit-opportunity-radar.discovery-run/v1":
        raise MarketEvidenceError("stage manifest schema is invalid")
    if (
        manifest.get("stage") != "market_gate_rules"
        or manifest.get("state") != "waiting_for_market_evidence"
        or manifest.get("waiting_for") != "market_evidence"
        or manifest.get("required_next_steps") != ["market_evidence"]
    ):
        raise MarketEvidenceError("run-dir is not a market-gate-rules waiting stage")
    for field in ("batch_id", "plan_digest", "source_config_digest", "country", "locale", "rules_digest"):
        _require_text(manifest.get(field), f"stage-manifest.{field}", maximum=200)
    _require_sha(manifest["plan_digest"], "stage-manifest.plan_digest")
    _require_sha(manifest["source_config_digest"], "stage-manifest.source_config_digest")
    _require_sha(manifest["rules_digest"], "stage-manifest.rules_digest")
    for field in ("generated_at", "started_at", "finished_at"):
        _parse_time(manifest.get(field), f"stage-manifest.{field}")
    if manifest.get("manifest_digest") != _digest(
        {key: value for key, value in manifest.items() if key != "manifest_digest"}
    ):
        raise MarketEvidenceError("stage manifest digest does not match content")

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise MarketEvidenceError("stage artifacts are missing")
    names = set(artifacts)
    if not _RULES_STAGE_ARTIFACTS <= names or not names <= _RULES_STAGE_ARTIFACTS | {"public-web-search-receipt.json"}:
        raise MarketEvidenceError("market-gate-rules artifacts are incomplete")
    has_public = "public-web-search-receipt.json" in names
    channels = manifest.get("channels")
    has_public_channel = isinstance(channels, list) and any(
        isinstance(item, dict) and item.get("channel") == "public-web-search-receipt"
        for item in channels
    )
    if has_public != has_public_channel:
        raise MarketEvidenceError("public receipt/channel projection disagrees")
    files = manifest.get("files")
    if (
        not isinstance(files, list)
        or len(files) != len(set(files))
        or set(files) != names | {"stage-manifest.json"}
        or files[-1:] != ["stage-manifest.json"]
    ):
        raise MarketEvidenceError("stage files do not match artifacts")
    _validate_local_descriptors(run_dir, manifest, artifacts)

    try:
        raw_records, raw_bytes = _load_jsonl(run_dir / "raw-discovery.jsonl")
        _validate_raw_records(raw_records, manifest["batch_id"])
    except (DiscoveryRunError, OSError, ValueError, TypeError) as exc:
        raise MarketEvidenceError(str(exc)) from exc
    candidate_value, candidate_bytes = _read_strict_json(run_dir / "candidates.json", "candidates.json")
    try:
        candidates, relevant = _validate_reviewed_candidates(
            candidate_value, raw_records, manifest["batch_id"]
        )
    except Exception as exc:
        if isinstance(exc, MarketEvidenceError):
            raise
        raise MarketEvidenceError(str(exc)) from exc
    if not isinstance(candidate_value, list) or len(candidate_value) != len(candidates):
        raise MarketEvidenceError("candidate projection is invalid")
    clusters_value, clusters_bytes = _read_strict_json(run_dir / "keyword-clusters.json", "keyword-clusters.json")
    if not isinstance(clusters_value, list) or not clusters_value:
        raise MarketEvidenceError("keyword-clusters projection must be a non-empty array")
    for cluster in clusters_value:
        if not isinstance(cluster, dict) or not isinstance(cluster.get("cluster_id"), str):
            raise MarketEvidenceError("keyword-clusters projection is malformed")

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
    }
    if manifest.get("counts") != expected_counts:
        raise MarketEvidenceError("rules-stage counts do not match raw/candidate projections")

    prior_stage = manifest.get("prior_stage")
    if (
        not isinstance(prior_stage, dict)
        or prior_stage.get("stage") != "keyword_cluster"
        or prior_stage.get("state") != "waiting_for_market_gate_rules"
        or prior_stage.get("required_next_steps") != ["market_gate_rules"]
        or not _require_text(prior_stage.get("manifest_digest"), "prior_stage.manifest_digest", maximum=71)
    ):
        raise MarketEvidenceError("rules-stage prior lineage is invalid")
    if "keyword_cluster_template_binding" in manifest:
        raise MarketEvidenceError("consumed keyword-cluster binding remains active")
    old_binding = manifest.get("market_evidence_template_binding")
    if not isinstance(old_binding, dict) or old_binding.get("basis") != MARKET_PROJECTION_BASIS:
        raise MarketEvidenceError("active market template binding is invalid")

    market_value, market_bytes = _read_strict_json(
        run_dir / MARKET_EVIDENCE_TEMPLATE_NAME, MARKET_EVIDENCE_TEMPLATE_NAME
    )
    keyword_clusters = clusters_value
    metadata = manifest.get("market_gate_rules")
    if not isinstance(metadata, dict) or set(metadata) != {
        "schema_version", "author", "registered_at", "business_model", "rules_digest"
    }:
        raise MarketEvidenceError("market gate rules metadata is invalid")
    rules = metadata.get("rules")
    if rules is None:
        # P0-4a metadata historically omitted the rule object; the template is
        # the authoritative, already-bound projection in that case.
        rules = market_value.get("rules") if isinstance(market_value, dict) else None
    rules = _validate_rules(rules, "market gate rules")
    if metadata.get("rules_digest") != manifest["rules_digest"] or _digest(rules) != manifest["rules_digest"]:
        raise MarketEvidenceError("rules digest metadata is inconsistent")
    rules_receipt_value, rules_receipt_bytes = _read_strict_json(
        run_dir / MARKET_GATE_RULES_RECEIPT_NAME, MARKET_GATE_RULES_RECEIPT_NAME
    )
    normalized_rules_receipt, author, receipt_rules_digest = _validate_rules_receipt_projection(
        rules_receipt_value, manifest
    )
    if receipt_rules_digest != manifest["rules_digest"] or normalized_rules_receipt["rules"] != rules:
        raise MarketEvidenceError("rules receipt and registered rules disagree")
    if metadata.get("author") != author or metadata.get("registered_at") != normalized_rules_receipt["registered_at"]:
        raise MarketEvidenceError("rules metadata does not match its receipt")
    if metadata.get("business_model") != normalized_rules_receipt["business_model"]:
        raise MarketEvidenceError("rules business model does not match its receipt")

    _validate_market_template(manifest, market_value, market_bytes, keyword_clusters, rules)
    keyword_archive_bytes = _artifact_matches(
        run_dir, artifacts, MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME
    )
    keyword_archive_value, _ = _read_strict_json(
        run_dir / MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
        MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
    )
    if not isinstance(keyword_archive_value, dict) or keyword_archive_value.get("schema_version") != MARKET_EVIDENCE_TEMPLATE_SCHEMA:
        raise MarketEvidenceError("keyword-stage market template archive is invalid")
    keyword_archive_expected = {
        "schema_version": MARKET_EVIDENCE_TEMPLATE_SCHEMA,
        "receipt_kind": "market-evidence",
        "batch_id": manifest["batch_id"],
        "plan_digest": manifest["plan_digest"],
        "prior_stage_projection_digest": prior_stage["market_evidence_template_binding"]["sha256"],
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
            for cluster in keyword_clusters
        ],
        "instructions": (
            "Populate market evidence only through a later controlled receipt. "
            "No market metrics or pass/fail conclusion has been inferred."
        ),
    }
    if keyword_archive_value != keyword_archive_expected or keyword_archive_bytes != _pretty_json(keyword_archive_expected):
        raise MarketEvidenceError("keyword-stage market template archive is not receipt-derived")
    if prior_stage.get("artifacts", {}).get(MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME) != artifacts.get(MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME):
        raise MarketEvidenceError("historical keyword-stage archive descriptor is not carried forward")

    # Re-run the existing evidence projection validators.  These are semantic
    # checks, not just byte checks, and keep a resigned-but-contradictory stage
    # from becoming the input to a new market Gate.
    page_template_value, _ = _read_strict_json(run_dir / "page-review-template.json", "page-review-template.json")
    page_context = prior_stage.get("lineage") if isinstance(prior_stage.get("lineage"), dict) else {}
    try:
        _validate_page_template_projection(page_template_value, manifest, candidate_value, page_context)
        page_receipt_value, _ = _read_strict_json(run_dir / "page-review-receipt.json", "page-review-receipt.json")
        page_receipt_prior = page_context.get("lineage") if isinstance(page_context.get("lineage"), dict) else page_context
        _validate_page_receipt_projection(page_receipt_value, manifest, candidate_value, page_receipt_prior)
        keyword_manifest = copy.deepcopy(manifest)
        keyword_binding = page_context.get("keyword_cluster_template_binding")
        if isinstance(keyword_binding, dict):
            keyword_manifest["keyword_cluster_template_binding"] = keyword_binding
        keyword_template_value, keyword_template_bytes = _read_strict_json(
            run_dir / KEYWORD_CLUSTER_TEMPLATE_NAME, KEYWORD_CLUSTER_TEMPLATE_NAME
        )
        _validate_keyword_template(
            keyword_template_value, keyword_manifest, candidate_value, prior_stage,
            keyword_template_bytes,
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
        keyword_receipt_value, _, _, parsed_clusters = _validate_receipt(
            run_dir / "keyword-cluster-receipt.json", page_stub
        )
        expected_clusters = _build_clusters(page_stub, parsed_clusters, keyword_receipt_value)
        if keyword_clusters != expected_clusters or clusters_bytes != _pretty_json(expected_clusters):
            raise MarketEvidenceError("keyword-clusters are not receipt-derived")
    except Exception as exc:
        if isinstance(exc, MarketEvidenceError):
            raise
        raise MarketEvidenceError(str(exc)) from exc

    public_receipt_bytes = None
    if has_public:
        public_receipt_bytes = _artifact_matches(run_dir, artifacts, "public-web-search-receipt.json")
        public_value, _ = _read_strict_json(
            run_dir / "public-web-search-receipt.json", "public-web-search-receipt.json"
        )
        historical_public_summary = prior_stage.get("public_receipt_summary")
        public_summary = manifest.get("public_receipt_summary")
        if (
            not isinstance(historical_public_summary, dict)
            or public_summary != historical_public_summary
            or set(historical_public_summary) != {"schema_version", "provider", "actor", "observed_at", "receipt_digest"}
            or historical_public_summary.get("receipt_digest") != _bytes_digest(
                (run_dir / "public-web-search-receipt.json").read_bytes()
            )
            or historical_public_summary.get("schema_version") != public_value.get("schema_version")
            or historical_public_summary.get("provider") != public_value.get("provider")
            or historical_public_summary.get("actor") != public_value.get("actor")
            or historical_public_summary.get("observed_at") != public_value.get("observed_at")
        ):
            raise MarketEvidenceError("public receipt does not match immutable historical summary")
        public_checkpoint = prior_stage
        while isinstance(public_checkpoint, dict) and not (
            public_checkpoint.get("stage") == "discover"
            and public_checkpoint.get("state") == "waiting_for_source_receipt"
        ):
            public_checkpoint = public_checkpoint.get("lineage")
        if not isinstance(public_checkpoint, dict):
            raise MarketEvidenceError("public receipt lineage is incomplete")
        public_context = copy.deepcopy(manifest)
        public_context["prior_stage"] = copy.deepcopy(public_checkpoint)
        public_context["receipt"] = copy.deepcopy(historical_public_summary)
        try:
            _validate_public_receipt_lineage(public_context, raw_records, public_value)
        except (DiscoveryRunError, KeyError, TypeError, ValueError) as exc:
            raise MarketEvidenceError(str(exc)) from exc

    return _RulesStage(
        run_dir=run_dir,
        manifest=manifest,
        manifest_bytes=manifest_bytes,
        raw_bytes=raw_bytes,
        raw_records=raw_records,
        candidate_bytes=candidate_bytes,
        candidate_items=copy.deepcopy(candidate_value),
        keyword_clusters_bytes=clusters_bytes,
        keyword_clusters=copy.deepcopy(keyword_clusters),
        keyword_archive_bytes=keyword_archive_bytes,
        market_template_bytes=market_bytes,
        rules_receipt_bytes=rules_receipt_bytes,
        public_receipt_bytes=public_receipt_bytes,
    )


def _validate_metric(
    metric: Any,
    expected_keys: frozenset[str],
    label: str,
    *,
    country: str,
    locale: str | None = None,
    numeric_kind: str,
    registered_at: _dt.datetime,
    evaluated_at: _dt.datetime,
) -> tuple[dict[str, Any], _dt.datetime, MetricValue]:
    if not isinstance(metric, dict):
        raise MarketEvidenceError(f"{label} keys are invalid")
    allowed = expected_keys | {UNAVAILABLE_REASON_KEY}
    if set(metric) not in (expected_keys, allowed):
        raise MarketEvidenceError(f"{label} keys are invalid")
    try:
        parsed_value = parse_metric_value(metric, label, kind=numeric_kind)
    except MetricValueError as exc:
        raise MarketEvidenceError(str(exc)) from exc
    if parsed_value.available and set(metric) != expected_keys:
        raise MarketEvidenceError(f"{label} keys are invalid")
    provider = _require_text(metric.get("provider"), f"{label}.provider")
    if metric.get("country") != country:
        raise MarketEvidenceError(f"{label}.country does not match the plan")
    if locale is not None and metric.get("locale") != locale:
        raise MarketEvidenceError(f"{label}.locale does not match the plan")
    if metric.get("device") not in _DEVICES:
        raise MarketEvidenceError(f"{label}.device is invalid")
    observed_at = _parse_time(metric.get("observed_at"), f"{label}.observed_at")
    if observed_at < registered_at or observed_at > evaluated_at:
        raise MarketEvidenceError(f"{label}.observed_at is outside the registered/evaluated interval")
    result = copy.deepcopy(metric)
    result["provider"] = provider
    return result, observed_at, parsed_value


def _check(
    name: str,
    cluster_id: str,
    exact_keyword: str,
    actual: Any,
    expected: Any,
    passed: bool,
) -> dict[str, Any]:
    return {
        "check": name,
        "cluster_id": cluster_id,
        "exact_keyword": exact_keyword,
        "actual": actual,
        "expected": expected,
        "passed": bool(passed),
    }


def _validate_and_compute(
    stage: _RulesStage,
    receipt: Any,
    receipt_bytes: bytes,
    evaluated_at: str,
) -> tuple[dict[str, Any], bytes, dict[str, Any]]:
    if not isinstance(receipt, dict) or set(receipt) != _RECEIPT_KEYS:
        raise MarketEvidenceError("market evidence receipt keys are invalid")
    if receipt.get("schema_version") != MARKET_EVIDENCE_RECEIPT_SCHEMA:
        raise MarketEvidenceError("market evidence receipt schema is invalid")
    if receipt.get("batch_id") != stage.manifest["batch_id"] or receipt.get("plan_digest") != stage.manifest["plan_digest"]:
        raise MarketEvidenceError("market evidence receipt batch/plan binding is invalid")
    if receipt.get("prior_stage_manifest_digest") != stage.manifest["manifest_digest"]:
        raise MarketEvidenceError("market evidence receipt prior-stage digest is invalid")
    if receipt.get("rules_digest") != stage.manifest["rules_digest"]:
        raise MarketEvidenceError("market evidence receipt rules digest is invalid")
    _actor(receipt.get("author"), "market evidence receipt.author")
    evaluated = _parse_time(evaluated_at, "evaluated_at")
    registered = _parse_time(stage.manifest["market_gate_rules"]["registered_at"], "registered_at")
    if evaluated < registered:
        raise MarketEvidenceError("evaluated_at precedes registered_at")

    template = json.loads(stage.market_template_bytes.decode("utf-8"))
    expected_pairs = [
        (cluster["cluster_id"], keyword)
        for cluster in template["clusters"]
        for keyword in cluster["exact_keywords"]
    ]
    if len(expected_pairs) != len(set(expected_pairs)):
        raise MarketEvidenceError("market template contains duplicate exact keywords")
    items = receipt.get("items")
    if not isinstance(items, list) or not items:
        raise MarketEvidenceError("market evidence receipt items must be non-empty")
    actual_pairs: list[tuple[str, str]] = []
    validated_items: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], _dt.datetime, tuple[MetricValue, MetricValue, MetricValue]]] = []
    rules = stage.manifest["market_gate_rules"].get("rules")
    if rules is None:
        rules = template["rules"]
    rules = _validate_rules(rules)
    cluster_country = template["country"]
    cluster_locale = template["locale"]
    max_age = _dt.timedelta(days=rules["metric_freshness_days"])
    for index, item in enumerate(items, start=1):
        label = f"market evidence receipt.items[{index}]"
        if not isinstance(item, dict) or set(item) != _ITEM_KEYS:
            raise MarketEvidenceError(f"{label} keys are invalid")
        pair = (item.get("cluster_id"), item.get("exact_keyword"))
        if pair in actual_pairs or pair not in expected_pairs:
            raise MarketEvidenceError(f"{label} does not exactly reference one template keyword")
        if not isinstance(pair[0], str) or not pair[0].strip() or not isinstance(pair[1], str) or not pair[1].strip():
            raise MarketEvidenceError(f"{label} cluster_id/exact_keyword is invalid")
        volume, volume_at, volume_v = _validate_metric(
            item["search_volume"], _VOLUME_KEYS, f"{label}.search_volume",
            country=cluster_country, numeric_kind="int", registered_at=registered, evaluated_at=evaluated,
        )
        kd, kd_at, kd_v = _validate_metric(
            item["keyword_difficulty"], _KD_KEYS, f"{label}.keyword_difficulty",
            country=cluster_country, numeric_kind="kd", registered_at=registered, evaluated_at=evaluated,
        )
        cpc, cpc_at, cpc_v = _validate_metric(
            item["cpc"], _CPC_KEYS, f"{label}.cpc",
            country=cluster_country, numeric_kind="number", registered_at=registered, evaluated_at=evaluated,
        )
        if cpc["currency"] != rules["cpc_currency"]:
            raise MarketEvidenceError(f"{label}.cpc.currency does not match registered rules")
        serp = item["serp"]
        if not isinstance(serp, dict) or set(serp) != _SERP_KEYS:
            raise MarketEvidenceError(f"{label}.serp keys are invalid")
        if serp["intent"] not in _SERP_INTENTS:
            raise MarketEvidenceError(f"{label}.serp.intent is invalid")
        provider = _require_text(serp["provider"], f"{label}.serp.provider")
        if serp["country"] != cluster_country or serp["locale"] != cluster_locale:
            raise MarketEvidenceError(f"{label}.serp country/locale does not match the template")
        if serp["device"] not in _DEVICES:
            raise MarketEvidenceError(f"{label}.serp.device is invalid")
        serp_at = _parse_time(serp["observed_at"], f"{label}.serp.observed_at")
        if serp_at < registered or serp_at > evaluated:
            raise MarketEvidenceError(f"{label}.serp.observed_at is outside the registered/evaluated interval")
        reviewer = _actor(serp["reviewer"], f"{label}.serp.reviewer")
        if not isinstance(serp["ads_visible"], bool):
            raise MarketEvidenceError(f"{label}.serp.ads_visible must be boolean")
        if isinstance(serp["commercial_result_count"], bool) or not isinstance(serp["commercial_result_count"], int) or serp["commercial_result_count"] < 0:
            raise MarketEvidenceError(f"{label}.serp.commercial_result_count is invalid")
        result_summary = _require_text(serp["result_summary"], f"{label}.serp.result_summary", maximum=500)
        counterevidence = _require_text(serp["counterevidence"], f"{label}.serp.counterevidence", maximum=500)
        serp = copy.deepcopy(serp)
        serp.update({"provider": provider, "reviewer": reviewer, "result_summary": result_summary, "counterevidence": counterevidence})
        actual_pairs.append(pair)
        validated_items.append((volume, kd, cpc, serp, max(volume_at, kd_at, cpc_at, serp_at), (volume_v, kd_v, cpc_v)))

    if sorted(actual_pairs) != sorted(expected_pairs):
        raise MarketEvidenceError("market evidence receipt does not exactly cover all template keywords")

    checks: list[dict[str, Any]] = []
    for (cluster_id, keyword), (volume, kd, cpc, serp, _, (volume_v, kd_v, cpc_v)) in sorted(
        zip(actual_pairs, validated_items), key=lambda pair: pair[0]
    ):
        age_expectation = {
            "registered_at": registered.isoformat(),
            "evaluated_at": evaluated.isoformat(),
            "max_age_days": rules["metric_freshness_days"],
        }
        checks.extend(
            [
                _check("search_volume_min", cluster_id, keyword, volume_v.actual, {"operator": ">=", "value": rules["min_search_volume"]}, satisfies(volume_v, ">=", rules["min_search_volume"])),
                _check("keyword_difficulty_max", cluster_id, keyword, kd_v.actual, {"operator": "<=", "value": rules["max_kd"]}, satisfies(kd_v, "<=", rules["max_kd"])),
                _check("cpc_min", cluster_id, keyword, cpc_v.actual, {"operator": ">=", "value": rules["min_cpc"]}, satisfies(cpc_v, ">=", rules["min_cpc"])),
                _check("cpc_currency", cluster_id, keyword, cpc["currency"], {"operator": "==", "value": rules["cpc_currency"]}, cpc["currency"] == rules["cpc_currency"]),
                _check("serp_intent", cluster_id, keyword, serp["intent"], {"operator": "in", "value": rules["required_serp_intents"]}, serp["intent"] in rules["required_serp_intents"]),
                _check("search_volume_freshness", cluster_id, keyword, volume["observed_at"], age_expectation, evaluated - _parse_time(volume["observed_at"], "search_volume.observed_at") <= max_age),
                _check("keyword_difficulty_freshness", cluster_id, keyword, kd["observed_at"], age_expectation, evaluated - _parse_time(kd["observed_at"], "keyword_difficulty.observed_at") <= max_age),
                _check("cpc_freshness", cluster_id, keyword, cpc["observed_at"], age_expectation, evaluated - _parse_time(cpc["observed_at"], "cpc.observed_at") <= max_age),
                _check("serp_freshness", cluster_id, keyword, serp["observed_at"], age_expectation, evaluated - _parse_time(serp["observed_at"], "serp.observed_at") <= max_age),
            ]
        )
    outcome = "passed" if all(item["passed"] for item in checks) else "failed"
    gate = {
        "schema_version": MARKET_GATE_SCHEMA,
        "batch_id": stage.manifest["batch_id"],
        "plan_digest": stage.manifest["plan_digest"],
        "rules_digest": stage.manifest["rules_digest"],
        "market_evidence_receipt_digest": _bytes_digest(receipt_bytes),
        "evaluated_at": evaluated.isoformat(),
        "checks": checks,
        "outcome": outcome,
    }
    gate_bytes = (json.dumps(gate, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return gate, gate_bytes, {"evaluated_at": evaluated.isoformat(), "outcome": outcome}


def _pretty_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def continue_market_evidence(
    run_dir: Path,
    receipt: Path,
    output_dir: Path,
    *,
    evaluated_at: str | None = None,
) -> DiscoveryRunResult:
    """Consume a complete market evidence receipt and publish a computed Gate."""
    try:
        prior = _validate_rules_stage(Path(run_dir))
        receipt_value, receipt_bytes = _read_strict_json(Path(receipt), MARKET_EVIDENCE_RECEIPT_NAME)
        if evaluated_at is None:
            evaluated_at = _dt.datetime.now(_dt.timezone.utc).isoformat()
        gate, gate_bytes, summary = _validate_and_compute(
            prior, receipt_value, receipt_bytes, evaluated_at
        )

        old_binding = copy.deepcopy(prior.manifest["market_evidence_template_binding"])
        rules_archive_artifact = _artifact(
            MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME,
            prior.market_template_bytes,
            "application/json",
        )
        output_artifacts = copy.deepcopy(prior.manifest["artifacts"])
        output_artifacts.pop(MARKET_EVIDENCE_TEMPLATE_NAME, None)
        output_artifacts[MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME] = rules_archive_artifact
        receipt_artifact = _artifact(MARKET_EVIDENCE_RECEIPT_NAME, receipt_bytes, "application/json")
        gate_artifact = _artifact(MARKET_GATE_NAME, gate_bytes, "application/json")
        output_artifacts[MARKET_EVIDENCE_RECEIPT_NAME] = receipt_artifact
        output_artifacts[MARKET_GATE_NAME] = gate_artifact

        prior_stage_artifacts = copy.deepcopy(output_artifacts)
        prior_stage_artifacts.pop(MARKET_EVIDENCE_RECEIPT_NAME, None)
        prior_stage_artifacts.pop(MARKET_GATE_NAME, None)
        prior_stage_input = copy.deepcopy(prior.manifest.get("input_artifacts", {}))
        prior_stage_input.pop(MARKET_EVIDENCE_TEMPLATE_NAME, None)
        prior_stage_input[MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME] = copy.deepcopy(rules_archive_artifact)
        prior_stage_input.pop(MARKET_GATE_NAME, None)
        prior_stage_input.pop(MARKET_EVIDENCE_RECEIPT_NAME, None)
        prior_stage_artifacts[MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME] = copy.deepcopy(rules_archive_artifact)
        prior_stage_files = [
            name for name in prior.manifest["files"]
            if name not in {"stage-manifest.json", MARKET_EVIDENCE_TEMPLATE_NAME}
        ]
        if MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME not in prior_stage_files:
            prior_stage_files.append(MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME)
        prior_stage = {
            "stage": prior.manifest["stage"],
            "state": prior.manifest["state"],
            "waiting_for": prior.manifest["waiting_for"],
            "required_next_steps": copy.deepcopy(prior.manifest["required_next_steps"]),
            "manifest_digest": prior.manifest["manifest_digest"],
            "projection_digest": old_binding["sha256"],
            "input_artifacts": prior_stage_input,
            "artifacts": prior_stage_artifacts,
            "output_artifacts": copy.deepcopy(prior_stage_artifacts),
            "files": prior_stage_files,
            "market_evidence_template_binding": old_binding,
            "rules_digest": prior.manifest["rules_digest"],
            "market_gate_rules": copy.deepcopy(prior.manifest.get("market_gate_rules", {})),
            "receipt": copy.deepcopy(prior.manifest.get("receipt", {})),
            "public_receipt_summary": copy.deepcopy(prior.manifest.get("public_receipt_summary")),
            "lineage": copy.deepcopy(prior.manifest.get("prior_stage", {})),
        }

        manifest = copy.deepcopy(prior.manifest)
        manifest.pop("market_evidence_template_binding", None)
        manifest.update(
            {
                "stage": "market_gate",
                "state": "ready_for_acceptance",
                "waiting_for": "discovery_acceptance",
                "required_next_steps": ["discovery_acceptance"],
                "generated_at": summary["evaluated_at"],
                "started_at": summary["evaluated_at"],
                "finished_at": summary["evaluated_at"],
                "counts": {**prior.manifest["counts"], "market_evidence_count": 1},
                "artifacts": output_artifacts,
                "output_artifacts": copy.deepcopy(output_artifacts),
                "market_gate": {
                    "schema_version": MARKET_GATE_SCHEMA,
                    "rules_digest": prior.manifest["rules_digest"],
                    "market_evidence_receipt_digest": _bytes_digest(receipt_bytes),
                    "evaluated_at": summary["evaluated_at"],
                    "outcome": summary["outcome"],
                },
                "receipt": {
                    "schema_version": MARKET_EVIDENCE_RECEIPT_SCHEMA,
                    "author": copy.deepcopy(receipt_value["author"]),
                    "evaluated_at": summary["evaluated_at"],
                    "market_evidence_receipt_digest": _bytes_digest(receipt_bytes),
                },
                "adapter_versions": {
                    **copy.deepcopy(prior.manifest.get("adapter_versions", {})),
                    "market-evidence-receipt": "MarketEvidenceReceipt/v1",
                },
                "prior_stage": prior_stage,
                "limitations": [
                    *prior.manifest.get("limitations", []),
                    "market Gate is computed from supplied provider receipts; no provider was contacted by the CLI",
                ],
            }
        )
        manifest["files"] = [
            name for name in prior.manifest["files"]
            if name not in {"stage-manifest.json", MARKET_EVIDENCE_TEMPLATE_NAME}
        ]
        if MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME not in manifest["files"]:
            manifest["files"].append(MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME)
        manifest["files"].extend([MARKET_EVIDENCE_RECEIPT_NAME, MARKET_GATE_NAME, "stage-manifest.json"])
        manifest["input_artifacts"] = copy.deepcopy(prior.manifest.get("input_artifacts", {}))
        manifest["input_artifacts"].pop(MARKET_EVIDENCE_TEMPLATE_NAME, None)
        manifest["input_artifacts"][MARKET_EVIDENCE_RULES_STAGE_ARCHIVE_NAME] = copy.deepcopy(rules_archive_artifact)
        manifest["input_artifacts"]["prior-stage-manifest.json"] = {
            "scope": "prior market-gate-rules stage-manifest.json",
            "mime": "application/json",
            "size": len(prior.manifest_bytes),
            "sha256": _bytes_digest(prior.manifest_bytes),
        }
        manifest["input_artifacts"][MARKET_EVIDENCE_RECEIPT_NAME] = copy.deepcopy(receipt_artifact)
        manifest["input_artifacts"][MARKET_GATE_NAME] = copy.deepcopy(gate_artifact)
        manifest.pop("manifest_digest", None)
        manifest["manifest_digest"] = _digest(manifest)

        _publish(
            Path(output_dir),
            raw_bytes=prior.raw_bytes,
            candidate_bytes=prior.candidate_bytes,
            receipt_bytes=prior.public_receipt_bytes,
            page_review_template_bytes=_read_regular(prior.run_dir / "page-review-template.json", "page-review-template.json"),
            page_review_receipt_bytes=_read_regular(prior.run_dir / "page-review-receipt.json", "page-review-receipt.json"),
            keyword_cluster_template_bytes=_read_regular(prior.run_dir / KEYWORD_CLUSTER_TEMPLATE_NAME, KEYWORD_CLUSTER_TEMPLATE_NAME),
            keyword_cluster_receipt_bytes=_read_regular(prior.run_dir / "keyword-cluster-receipt.json", "keyword-cluster-receipt.json"),
            keyword_clusters_bytes=prior.keyword_clusters_bytes,
            market_gate_rules_receipt_bytes=prior.rules_receipt_bytes,
            market_evidence_keyword_stage_archive_bytes=prior.keyword_archive_bytes,
            market_evidence_rules_stage_archive_bytes=prior.market_template_bytes,
            market_evidence_receipt_bytes=receipt_bytes,
            market_gate_bytes=gate_bytes,
            manifest=manifest,
        )
        return DiscoveryRunResult(output_dir=Path(output_dir), stage_manifest=manifest)
    except MarketEvidenceError:
        raise
    except (DiscoveryRunError, OSError, ValueError, KeyError, TypeError) as exc:
        raise MarketEvidenceError(str(exc)) from exc
    except Exception as exc:
        raise MarketEvidenceError(f"market-evidence continuation failed: {type(exc).__name__}") from None
