---
name: reddit-radar-market-evidence
description: "Import complete provider and SERP evidence for a rules-bound keyword template and let the Radar CLI compute the registered market Gate."
---

# Reddit Radar Market Evidence

Use this Skill only when a rules stage is waiting for `market_evidence` and has
published a rules-bound `market-evidence-template.json`. This Skill coordinates
an approved external provider or human SERP reviewer; it does not contact a
provider, browse, scrape, or infer market facts. The rules-stage template and
its frozen `rules_digest` are the sole scope for the receipt.

## Evidence collection boundary

- An approved SEO provider or human reviewer must supply evidence for every
  cluster's every `exact_keyword`, exactly once. If provider access, review
  authorization, or any keyword's evidence is missing, stop and request the
  missing evidence. Never fill a gap with a guess, old report, search snippet,
  zero, or a default value.
- Keep evidence bounded. Store numeric values and short metadata only; do not
  copy long SERP pages, post/comment bodies, or private credentials. A SERP
  `result_summary` and `counterevidence` are each non-empty and at most 500
  characters and must describe the reviewed result page, not promise demand or
  payment.
- `serp.reviewer` identifies the actor who reviewed the SERP evidence. A
  snippet or a provider's keyword metric is not, by itself, proof that the SERP
  was reviewed.

## Receipt contract

Create a closed `market_evidence_receipt_v1` receipt. Its top level contains
only `schema_version`, `batch_id`, `plan_digest`, `prior_stage_manifest_digest`,
`rules_digest`, `author`, and `items`:

```json
{
  "schema_version": "market_evidence_receipt_v1",
  "batch_id": "<from rules-stage manifest>",
  "plan_digest": "<from rules-stage manifest>",
  "prior_stage_manifest_digest": "<from rules-stage manifest>",
  "rules_digest": "<from rules-stage manifest>",
  "author": {"actor_type": "human", "actor_id": "<approved author>"},
  "items": [
    {
      "cluster_id": "<exact cluster id from template>",
      "exact_keyword": "<exact keyword from template>",
      "search_volume": {
        "value": "<non-negative integer>",
        "provider": "<provider>",
        "country": "<template country>",
        "device": "all",
        "observed_at": "<timezone-aware ISO-8601>"
      },
      "keyword_difficulty": {
        "value": "<finite number 0..100>",
        "provider": "<provider>",
        "country": "<template country>",
        "device": "all",
        "observed_at": "<timezone-aware ISO-8601>"
      },
      "cpc": {
        "value": "<finite number >=0>",
        "currency": "<rules currency>",
        "provider": "<provider>",
        "country": "<template country>",
        "device": "all",
        "observed_at": "<timezone-aware ISO-8601>"
      },
      "serp": {
        "intent": "<allowed intent>",
        "provider": "<provider>",
        "country": "<template country>",
        "locale": "<template locale>",
        "device": "all",
        "observed_at": "<timezone-aware ISO-8601>",
        "reviewer": {"actor_type": "human", "actor_id": "<SERP reviewer>"},
        "ads_visible": "<boolean>",
        "commercial_result_count": "<non-negative integer>",
        "result_summary": "<short reviewed SERP evidence, <=500 characters>",
        "counterevidence": "<short counterevidence or uncertainty, <=500 characters>"
      }
    }
  ]
}
```

Angle-bracket values above are required evidence, not defaults or literal
values. The allowed SERP intents are `informational`, `commercial`,
`transactional`, `navigational`, `local`, and `mixed`. Numeric booleans,
negative values, NaN, Infinity, naive timestamps, and timestamps before the
registered rules time are invalid. Evidence timestamps must also satisfy the
registered rules time. The configured freshness window is a business Gate
check evaluated at import time; an otherwise valid but stale observation is
allowed into a failed business Gate.

Do not add `checks`, `status`, `pass`, `failed`, `outcome`, `evaluated_at`, or
arbitrary fields to the receipt. The CLI computes those from the frozen rules
and the current evaluation time.

## Fixed continuation

After all exact keywords have complete evidence, import only to a new output
directory:

```bash
python3.11 -m src.reddit_radar.cli discover continue \
  --run-dir <market-gate-rules-stage> \
  --receipt-kind market-evidence \
  --receipt <market-evidence-receipt.json> \
  --output-dir <new-output-dir>
```

The CLI revalidates the rules stage, all carried evidence artifacts, bindings,
batch/plan/rules digests, exact `(cluster_id, exact_keyword)` coverage, metric
types, metadata, timestamps, and duplicate JSON keys before publication. It
preserves the original receipt bytes and archives the consumed rules-stage
template as `market-evidence-template.rules-stage.json`. It does not accept a
self-reported Gate result.

## Gate result and stopping rules

- A technically valid complete receipt exits successfully whether the computed
  business outcome is `passed` or `failed`. The generated `market-gate.json`
  contains independently recomputable checks (nine checks per exact keyword in
  the current rules contract), and the stage proceeds to
  `ready_for_acceptance` with `required_next_steps=["discovery_acceptance"]`.
- A failed business check is not an import error. Do not alter the receipt or
  rules to force a pass. Do not begin acceptance, interviews, landing pages,
  payment tests, or opportunity-card changes in this Skill.
- Missing/extra/duplicate exact keywords; mismatched cluster, country, locale,
  currency, intent, device, provider metadata; naive, unparseable, before-
  registration, or otherwise out-of-interval timestamps; invalid metric types;
  incomplete SERP review; duplicate JSON keys; rules/template/public lineage
  tamper; path traversal, ancestor symlink, output collision, or malformed
  artifacts must fail closed with no output directory and no prior-stage
  mutation. A timestamp that is valid but older than the configured freshness
  window is not in this technical-failure list: it produces false freshness
  checks and a `failed` market Gate.
- Inspect `market-gate.json`, the computed `checks`, receipt digest, archived
  template, rules receipt, and all artifact descriptors. A passed market Gate
  is not proof of purchase intent; public volume, KD, CPC, and SERP signals do
  not replace customer validation.

This Skill makes no network request and does not implement public search, OAuth,
page review, keyword semantics, market rules registration, acceptance, or
opportunity-card generation.
