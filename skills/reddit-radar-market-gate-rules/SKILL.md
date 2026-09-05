---
name: reddit-radar-market-gate-rules
description: "Register an explicitly approved business model and typed market-gate thresholds before any market metrics are collected, then hand off to the empty market-evidence checkpoint."
---

# Reddit Radar Market Gate Rules

Use this Skill only when a valid keyword-cluster stage is waiting for
`market_gate_rules` and has published `market-evidence-template.json`. This is
an authorization and reproducibility boundary, not a metrics collector or a
market evaluator. The user or an explicitly approved decision supplies every
value; the Skill must stop and request that decision when any value is missing
or ambiguous instead of choosing defaults.

## Explicit input boundary

The keyword-stage template and its prior artifacts are immutable evidence. Do
not alter keywords, clusters, candidates, provenance, or region. Register one
receipt with exactly these fields:

```json
{
  "schema_version": "market_gate_rules_receipt_v1",
  "batch_id": "<from stage-manifest.json>",
  "plan_digest": "<from stage-manifest.json>",
  "prior_stage_manifest_digest": "<from stage-manifest.json>",
  "author": {"actor_type": "human", "actor_id": "<approved author>"},
  "registered_at": "<timezone-aware ISO-8601>",
  "business_model": "<explicit model, <=300 characters>",
  "rules": {
    "min_search_volume": "<explicit integer >=0>",
    "max_kd": "<explicit finite number 0..100>",
    "min_cpc": "<explicit finite number >=0>",
    "cpc_currency": "<explicit three-letter uppercase currency>",
    "required_serp_intents": ["<explicit allowed intent>"],
    "metric_freshness_days": "<explicit integer 1..365>",
    "keyword_scope": "all_exact",
    "logic": "all"
  }
}
```

Angle-bracket values above are required explicit decisions, not defaults and
not literal values to submit.

The rules object is closed and typed:

- `min_search_volume` is an integer >= 0; booleans are not integers here.
- `max_kd` is a finite number from 0 through 100.
- `min_cpc` is a finite number >= 0.
- `cpc_currency` is exactly three uppercase ASCII letters.
- `required_serp_intents` is non-empty, unique, and uses only
  `informational`, `commercial`, `transactional`, `navigational`, `local`, or
  `mixed`.
- `metric_freshness_days` is an integer from 1 through 365; booleans are
  rejected.
- `keyword_scope` is exactly `all_exact`; `logic` is exactly `all`.

Do not include or self-report `rules_digest`, `status`, `passed`, `failed`,
`outcome`, metrics, or arbitrary keys. Do not convert natural-language wishes
into numeric thresholds. The canonical rules digest is computed by the CLI and
becomes the immutable reference for later stages.

## Fixed continuation

After the explicit values are confirmed, import only with a new output
directory:

```bash
python3.11 -m src.reddit_radar.cli discover continue \
  --run-dir <keyword-cluster-stage> \
  --receipt-kind market-gate-rules \
  --receipt <market-gate-rules-receipt.json> \
  --output-dir <new-output-dir>
```

The CLI revalidates the keyword-stage manifest, market template, keyword
clusters/receipt/template, page/public evidence, artifact paths and byte
digests, then atomically publishes the next projection. It preserves the
original `market-gate-rules-receipt.json` bytes and archives the consumed
keyword-stage template as
`market-evidence-template.keyword-stage.json`; both descriptors must be
independently readable and hashable. Duplicate JSON object keys, including
nested `author` or `rules` keys, are invalid.

## Result boundary

A successful registration must:

- set `stage=market_gate_rules`, `state=waiting_for_market_evidence`,
  `waiting_for=market_evidence`, and
  `required_next_steps=["market_evidence"]`;
- expose one active `market_evidence_template_binding` and preserve prior
  lineage, including the archived keyword-stage template;
- publish a new `market-evidence-template.json` containing the explicit
  business model, rules, rules digest, batch/plan/region bindings, and exact
  keyword slots;
- leave every metric slot (`search_volume`, `keyword_difficulty`, `cpc`,
  `serp_intent`) as `null`. `observed_at` for later metrics must be on or after
  `registered_at`.

Do not collect search volume, KD, CPC, SERP results, or compute pass/fail in
this Skill. Do not claim demand, purchase intent, or a completed market Gate.

## Fail-closed and compliance

Missing decisions, extra receipt keys, duplicate terms/intent values, booleans
used as numbers, NaN/Infinity, out-of-range values, invalid currency or enum,
batch/plan/prior digest mismatch, template or artifact tampering, invalid
archive/readback, path traversal, ancestor symlinks, output collision, or
malformed/duplicate-key JSON must fail closed with no published output and no
mutation of the prior stage. Never store tokens, private machine paths, long
post/comment text, or contact data. This Skill makes no network requests and
does not start the later market-evidence or opportunity-card stages.
