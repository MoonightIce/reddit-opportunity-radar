from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, Mapping

from .discovery_plan import _bytes_digest, _digest


PUBLIC_CHANNEL = "public-web-search-receipt"
PUBLIC_TEMPLATE_NAME = "public-web-search-template.json"
PUBLIC_RECEIPT_NAME = "public-web-search-receipt.json"
PUBLIC_TEMPLATE_SCHEMA = "public_web_search_template_v1"
PUBLIC_RECEIPT_SCHEMA = "public_web_search_receipt_v1"
PUBLIC_PROJECTION_SCHEMA = "public_web_search_prior_stage_projection_v1"
PUBLIC_PROJECTION_BASIS = (
    "sha256 of canonical stage-manifest JSON after removing manifest_digest, "
    "template_binding, the public template artifact descriptors, and the template file entry"
)
PUBLIC_QUERY_PROJECTION_KEYS = (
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
)


def _pretty_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def public_template_projection(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Return the non-self-referential manifest projection bound by a template."""
    projection = deepcopy(dict(manifest))
    projection.pop("manifest_digest", None)
    projection.pop("template_binding", None)
    for field in ("artifacts", "output_artifacts"):
        descriptors = projection.get(field)
        if isinstance(descriptors, dict):
            descriptors.pop(PUBLIC_TEMPLATE_NAME, None)
    files = projection.get("files")
    if isinstance(files, list):
        projection["files"] = [name for name in files if name != PUBLIC_TEMPLATE_NAME]
    return projection


def public_template_projection_digest(manifest: Mapping[str, Any]) -> str:
    return _digest(public_template_projection(manifest))


def public_query_projection(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Project a plan QuerySpec into the public receipt/template contract."""
    return {key: spec[key] for key in PUBLIC_QUERY_PROJECTION_KEYS}


def attach_public_web_search_template(
    plan: Mapping[str, Any], manifest: dict[str, Any]
) -> bytes | None:
    """Attach a plan-derived public-search template and refresh manifest integrity."""
    query_specs = [
        dict(spec)
        for spec in plan.get("query_specs", [])
        if spec.get("channel") == PUBLIC_CHANNEL
    ]
    if not query_specs:
        return None

    projection_digest = public_template_projection_digest(manifest)
    template = {
        "schema_version": PUBLIC_TEMPLATE_SCHEMA,
        "receipt_kind": "public-web-search",
        "batch_id": plan["batch_id"],
        "plan_digest": plan["plan_digest"],
        "prior_stage_projection_digest": projection_digest,
        "prior_stage_projection_digest_basis": PUBLIC_PROJECTION_BASIS,
        "exclude_patterns": list(plan.get("exclude_patterns", [])),
        "queries": [public_query_projection(spec) for spec in query_specs],
        "instructions": (
            "Use the listed public Web Search queries only. The Radar CLI does not search the web; "
            "submit observed Reddit thread results in the receipt schema."
        ),
    }
    template_bytes = _pretty_json(template)
    descriptor = {
        "path": PUBLIC_TEMPLATE_NAME,
        "mime": "application/json",
        "size": len(template_bytes),
        "sha256": _bytes_digest(template_bytes),
    }
    manifest.setdefault("artifacts", {})[PUBLIC_TEMPLATE_NAME] = descriptor
    manifest.setdefault("output_artifacts", {})[PUBLIC_TEMPLATE_NAME] = descriptor
    manifest["files"] = [
        "raw-discovery.jsonl",
        "candidates.json",
        PUBLIC_TEMPLATE_NAME,
        "stage-manifest.json",
    ]
    manifest["template_binding"] = {
        "schema_version": PUBLIC_PROJECTION_SCHEMA,
        "sha256": projection_digest,
        "basis": PUBLIC_PROJECTION_BASIS,
    }
    manifest.pop("manifest_digest", None)
    manifest["manifest_digest"] = _digest(manifest)
    return template_bytes
