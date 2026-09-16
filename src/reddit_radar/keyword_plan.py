"""S1: freeze a Semrush-first keyword plan before any metric is seen.

The plan names which Semrush lookups to run and, critically, freezes the
filter thresholds *first*.  Every later stage compares metrics against the
`rules_digest` published here, so thresholds can never be tuned after the
numbers arrive.  Nothing in this module reaches the network.

Threshold provenance is mandatory (``rules_source``/``rules_rationale``): the
EV batch froze 100/45/0.5 with no recorded origin and it took a full audit to
discover those values matched no documented standard.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .discovery_plan import (
    _bytes_digest,
    _digest,
    _pretty_json,
    _publish_staging_directory,
)

SCHEMA_VERSION = "reddit-opportunity-radar.keyword-plan/v1"
MANIFEST_SCHEMA_VERSION = "reddit-opportunity-radar.keyword-plan-manifest/v1"
TEMPLATE_SCHEMA_VERSION = "reddit-opportunity-radar.semrush-export-template/v1"

SEMRUSH_REPORTS = frozenset({"keyword_variations", "keyword_magic", "related_keywords"})
DEVICES = frozenset({"all", "desktop", "mobile"})
SERP_INTENTS = frozenset({"informational", "commercial", "transactional", "navigational"})
EXPORT_COLUMNS = ("Keyword", "Volume", "Keyword Difficulty", "CPC")

_BATCH_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SEED_TERM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 '&+-]{0,79}$")
_DOMAIN = re.compile(r"^[a-z0-9][a-z0-9 _-]{0,39}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_LOCALE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class KeywordPlanError(ValueError):
    """Raised when a keyword plan or its frozen rules are invalid."""


def _text(value: Any, label: str, *, limit: int = 500) -> str:
    if not isinstance(value, str) or not value.strip():
        raise KeywordPlanError(f"{label} must be a non-empty string")
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise KeywordPlanError(f"{label} exceeds {limit} characters")
    return cleaned


def _number(value: Any, label: str, *, minimum: float, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise KeywordPlanError(f"{label} must be a number")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise KeywordPlanError(f"{label} must be finite")
    if number < minimum or (maximum is not None and number > maximum):
        bound = f"{minimum}..{maximum}" if maximum is not None else f">= {minimum}"
        raise KeywordPlanError(f"{label} must be {bound}")
    return number


def _seed_id(payload: Mapping[str, Any]) -> str:
    """Identity is derived from the lookup a seed describes, never supplied."""
    basis = {
        "term": payload["seed_term"].casefold(),
        "domain": (payload["domain_filter"] or "").casefold(),
        "report": payload["report"],
        "country": payload["country"],
        "device": payload["device"],
        "locale": payload["locale"],
    }
    return "seed_" + hashlib.sha256(
        json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def validate_rules(rules: Any) -> dict[str, Any]:
    """Validate the frozen threshold block, provenance included."""
    if not isinstance(rules, Mapping):
        raise KeywordPlanError("rules must be an object")
    expected = {
        "max_kd", "min_cpc", "cpc_currency", "min_search_volume",
        "excluded_intents", "exclude_patterns", "rank_by", "shortlist_size",
        "rules_source", "rules_rationale",
    }
    if set(rules) != expected:
        missing = sorted(expected - set(rules))
        extra = sorted(set(rules) - expected)
        raise KeywordPlanError(f"rules keys are invalid (missing={missing} unexpected={extra})")

    parsed: dict[str, Any] = {
        "max_kd": _number(rules["max_kd"], "rules.max_kd", minimum=0, maximum=100),
        "min_cpc": _number(rules["min_cpc"], "rules.min_cpc", minimum=0),
        "min_search_volume": _number(
            rules["min_search_volume"], "rules.min_search_volume", minimum=0
        ),
    }
    if parsed["min_search_volume"] != int(parsed["min_search_volume"]):
        raise KeywordPlanError("rules.min_search_volume must be a whole number")
    parsed["min_search_volume"] = int(parsed["min_search_volume"])

    currency = _text(rules["cpc_currency"], "rules.cpc_currency", limit=3)
    if not _CURRENCY.match(currency):
        raise KeywordPlanError("rules.cpc_currency must be a 3-letter code")
    parsed["cpc_currency"] = currency

    intents = rules["excluded_intents"]
    if not isinstance(intents, Sequence) or isinstance(intents, str):
        raise KeywordPlanError("rules.excluded_intents must be an array")
    normalized = [_text(item, "rules.excluded_intents[]", limit=20) for item in intents]
    if len(normalized) != len(set(normalized)) or not set(normalized) <= SERP_INTENTS:
        raise KeywordPlanError("rules.excluded_intents contains unknown or duplicate intents")
    if set(normalized) == SERP_INTENTS:
        raise KeywordPlanError("rules.excluded_intents cannot exclude every intent")
    parsed["excluded_intents"] = sorted(normalized)

    patterns = rules["exclude_patterns"]
    if not isinstance(patterns, Sequence) or isinstance(patterns, str):
        raise KeywordPlanError("rules.exclude_patterns must be an array")
    cleaned = [_text(item, "rules.exclude_patterns[]", limit=60).casefold() for item in patterns]
    if len(cleaned) != len(set(cleaned)):
        raise KeywordPlanError("rules.exclude_patterns contains duplicates")
    parsed["exclude_patterns"] = sorted(cleaned)

    if rules["rank_by"] != "kdroi":
        raise KeywordPlanError("rules.rank_by must be kdroi")
    parsed["rank_by"] = "kdroi"
    parsed["rank_formula"] = "volume * cpc / kd"

    size = rules["shortlist_size"]
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 500:
        raise KeywordPlanError("rules.shortlist_size must be an integer from 1 to 500")
    parsed["shortlist_size"] = size

    # Provenance is not optional.  An unsourced threshold becomes a magic
    # number nobody can audit later.
    parsed["rules_source"] = _text(rules["rules_source"], "rules.rules_source")
    parsed["rules_rationale"] = _text(rules["rules_rationale"], "rules.rules_rationale")
    return parsed


def _validate_seed(entry: Any, index: int) -> dict[str, Any]:
    label = f"seeds[{index}]"
    if not isinstance(entry, Mapping):
        raise KeywordPlanError(f"{label} must be an object")
    if set(entry) - {"seed_term", "domain_filter", "report"}:
        raise KeywordPlanError(f"{label} has unexpected keys")

    term = _text(entry.get("seed_term"), f"{label}.seed_term", limit=80)
    if not _SEED_TERM.match(term):
        raise KeywordPlanError(f"{label}.seed_term contains unsupported characters")

    domain = entry.get("domain_filter")
    if domain is not None:
        domain = _text(domain, f"{label}.domain_filter", limit=40).casefold()
        if not _DOMAIN.match(domain):
            raise KeywordPlanError(f"{label}.domain_filter contains unsupported characters")

    report = entry.get("report") or "keyword_variations"
    if report not in SEMRUSH_REPORTS:
        raise KeywordPlanError(f"{label}.report must be one of {sorted(SEMRUSH_REPORTS)}")
    return {"seed_term": term, "domain_filter": domain, "report": report}


def build_keyword_plan(
    *,
    batch_id: str,
    seeds: Sequence[Mapping[str, Any]],
    rules: Mapping[str, Any],
    country: str = "US",
    locale: str = "en-US",
    device: str = "desktop",
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Compile seeds and frozen rules into a re-verifiable keyword plan."""
    if not _BATCH_ID.match(batch_id or ""):
        raise KeywordPlanError("batch_id is invalid")
    if not _COUNTRY.match(country or ""):
        raise KeywordPlanError("country must be a 2-letter uppercase code")
    if not _LOCALE.match(locale or ""):
        raise KeywordPlanError("locale must look like en-US")
    if device not in DEVICES:
        raise KeywordPlanError(f"device must be one of {sorted(DEVICES)}")
    if not isinstance(seeds, Sequence) or isinstance(seeds, (str, bytes)) or not seeds:
        raise KeywordPlanError("seeds must be a non-empty array")

    frozen = validate_rules(rules)

    specs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(seeds, start=1):
        base = _validate_seed(entry, index)
        spec = {
            **base,
            "country": country,
            "locale": locale,
            "device": device,
            "currency": frozen["cpc_currency"],
            "expected_columns": list(EXPORT_COLUMNS),
        }
        spec["seed_id"] = _seed_id(spec)
        if spec["seed_id"] in seen:
            raise KeywordPlanError(
                f"seeds[{index}] duplicates an earlier seed "
                f"(same term, domain, report, country, device and locale)"
            )
        seen.add(spec["seed_id"])
        specs.append(spec)

    timestamp = generated_at or _dt.datetime.now(_dt.timezone.utc).astimezone().replace(
        microsecond=0
    ).isoformat()

    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": "keyword_plan",
        "state": "planned",
        "batch_id": batch_id,
        "generated_at": timestamp,
        "country": country,
        "locale": locale,
        "device": device,
        "rules": frozen,
        "rules_digest": _digest(frozen),
        "seed_specs": specs,
        "counts": {
            "seeds": len(specs),
            "domain_scoped": sum(1 for s in specs if s["domain_filter"]),
            "bare_seeds": sum(1 for s in specs if not s["domain_filter"]),
        },
    }
    plan["plan_digest"] = _digest({k: v for k, v in plan.items() if k != "plan_digest"})
    return plan


def build_export_template(plan: Mapping[str, Any]) -> dict[str, Any]:
    """The human worklist: which Semrush lookups to run and how to filter."""
    rules = plan["rules"]
    kept = sorted(SERP_INTENTS - set(rules["excluded_intents"]))
    lookups = []
    for spec in plan["seed_specs"]:
        query = spec["seed_term"]
        if spec["domain_filter"]:
            query = f"{spec['domain_filter']} {spec['seed_term']}"
        lookups.append({
            "seed_id": spec["seed_id"],
            "semrush_query": query,
            "report": spec["report"],
            "database": spec["country"],
            "device": spec["device"],
            "export_as": f"{spec['seed_id']}.csv",
        })
    return {
        "schema_version": TEMPLATE_SCHEMA_VERSION,
        "batch_id": plan["batch_id"],
        "plan_digest": plan["plan_digest"],
        "rules_digest": plan["rules_digest"],
        "instructions": [
            "对每条 lookup 在 Semrush 中打开对应报表，确认 database/device 与本表一致。",
            f"筛选：Volume >= {rules['min_search_volume']}，KD <= {rules['max_kd']}，"
            f"CPC >= {rules['min_cpc']} {rules['cpc_currency']}。",
            f"意图保留 {kept}，排除 {rules['excluded_intents']}。",
            f"排除包含以下模式的词：{rules['exclude_patterns']}。",
            "导出 CSV 后交给 `keyword import`（S2）计算 kdroi 并排序。",
            "本阶段不得填写任何指标数值；阈值已冻结，导出后不可回头调整。",
        ],
        "required_columns": list(EXPORT_COLUMNS),
        "lookups": lookups,
    }


def write_keyword_plan(plan: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    """Atomically publish keyword-plan.json, the export template and a manifest."""
    if not isinstance(plan, Mapping) or plan.get("schema_version") != SCHEMA_VERSION:
        raise KeywordPlanError("invalid keyword plan")
    expected = _digest({k: v for k, v in plan.items() if k != "plan_digest"})
    if plan.get("plan_digest") != expected:
        raise KeywordPlanError("plan digest is invalid")

    target = Path(output_dir)
    if target.exists():
        raise KeywordPlanError(f"output directory already exists: {target}")
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(parent)))
    try:
        artifacts: dict[str, Any] = {}
        for name, payload in (
            ("keyword-plan.json", dict(plan)),
            ("semrush-export-template.json", build_export_template(plan)),
        ):
            data = _pretty_json(payload)
            (staging / name).write_bytes(data)
            artifacts[name] = {
                "path": name,
                "mime": "application/json",
                "size": len(data),
                "sha256": _bytes_digest(data),
            }

        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "batch_id": plan["batch_id"],
            "stage": "keyword_plan",
            "state": "waiting_for_semrush_export",
            "waiting_for": "semrush_export",
            "generated_at": plan["generated_at"],
            "started_at": plan["generated_at"],
            "finished_at": plan["generated_at"],
            "plan_digest": plan["plan_digest"],
            "rules_digest": plan["rules_digest"],
            "counts": dict(plan["counts"]),
            "adapter_versions": {"keyword_planner": SCHEMA_VERSION},
            "output_artifacts": artifacts,
            "artifacts": artifacts,
            "files": sorted([*artifacts, "manifest.json"]),
            "limitations": [
                "offline plan compilation only; no network request was made",
                "thresholds are frozen here and must not be changed after metrics arrive",
                "seed list is a convenience inventory, not a whitelist",
            ],
        }
        manifest["manifest_digest"] = _digest(manifest)
        (staging / "manifest.json").write_bytes(_pretty_json(manifest))
        _publish_staging_directory(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest
