---
name: reddit-radar-keyword-cluster
description: "Create and import evidence-backed keyword-cluster receipts from reviewed Reddit candidates, then hand off to the market-gate-rules checkpoint without collecting metrics."
---

# Reddit Radar Keyword Cluster

Use this Skill only when a discovery stage has published a valid
`keyword-cluster-template.json` and its next obligation is
`keyword_cluster_receipt`. The template and prior artifacts are the complete
evidence boundary. This Skill may help an authorized human or controlled LLM
organize the supplied reviewed evidence, but it does not browse, expand the
corpus, or infer semantics in the Python CLI.

## Evidence and semantic boundary

- Use only candidates in the template. Each candidate must already be
  `accessible` + `reviewed` + `relevant`; use its `candidate_id`, title,
  `review_summary`, and discovery references as the evidence. Do not add URLs,
  queries, posts, search snippets, scores, market data, or outside research.
- A human or approved Skill supplies `primary_keyword`, `variants`, `intent`,
  and `pain_statement`. Keep the pain statement grounded in the supplied
  review summaries. The CLI never derives a keyword, synonym, intent, or pain
  statement from title/query/summary and never adds variants.
- Do not claim search volume, keyword difficulty, CPC, SERP intent, demand,
  willingness to pay, or a market Gate. This step only prepares an auditable
  semantic handoff.

## Receipt contract

Create exactly one receipt with this top-level shape:

```json
{
  "schema_version": "keyword_cluster_receipt_v1",
  "batch_id": "<from stage-manifest.json>",
  "plan_digest": "<from stage-manifest.json>",
  "prior_stage_manifest_digest": "<from stage-manifest.json>",
  "author": {"actor_type": "human", "actor_id": "<approved author>"},
  "generated_at": "<timezone-aware ISO-8601>",
  "clusters": [
    {
      "primary_keyword": "<non-empty, <=160 characters>",
      "variants": ["<optional alternative wording>"],
      "intent": "informational",
      "pain_statement": "<non-empty, <=500 characters, evidence-grounded>",
      "candidate_ids": ["cand_<template candidate id>"],
      "keyword_evidence": [
        {"keyword": "<primary or variant>", "candidate_ids": ["cand_<id>"]}
      ]
    }
  ]
}
```

The receipt is closed: no `cluster_id`, `country`, `locale`, `query_ids`,
`channels`, `status`, `pass`, metrics, or arbitrary fields. `intent` must be
one of `informational`, `commercial`, `transactional`, `navigational`,
`local`, or `mixed`.

Normalize only Unicode display text (NFKC), trim/fold internal whitespace, and
casefold for comparisons. Within the whole receipt, a primary keyword or
variant may not normalize to a duplicate or conflict. Every cluster's
`keyword_evidence` must contain exactly the primary keyword and all variants,
each evidence list must be non-empty and a subset of that cluster's candidate
IDs, and:

```text
union(keyword_evidence[*].candidate_ids) == set(cluster.candidate_ids)
```

Every relevant candidate must appear in at least one cluster. Reusing a
candidate across clusters is allowed only when each containing cluster has its
own keyword evidence for that candidate.

## Fixed continuation

Import only through the fixed CLI command and a new output directory:

```bash
python3.11 -m src.reddit_radar.cli discover continue \
  --run-dir <keyword-cluster-checkpoint> \
  --receipt-kind keyword-cluster \
  --receipt <keyword-cluster-receipt.json> \
  --output-dir <new-output-dir>
```

The CLI recomputes `cluster_id` as
`kwc_<sha256(country + NUL + locale + NUL + normalized primary_keyword UTF-8 bytes)>`;
never provide or trust a receipt cluster ID. It validates the batch, plan,
prior manifest, template, reviewed candidate set, evidence union, artifact
bytes, and all lineage before atomic publication. The original receipt bytes
and all prior evidence artifacts are carried forward with independently
recomputable descriptors. Duplicate JSON object keys, including nested keys,
are invalid.

## Result and stopping rules

- A valid non-empty receipt publishes `keyword-clusters.json` and a
  `market-evidence-template.json` whose metric slots
  (`search_volume`, `keyword_difficulty`, `cpc`, `serp_intent`) remain `null`.
  The stage must be `waiting_for_market_gate_rules` with
  `required_next_steps=["market_gate_rules"]`.
- Do not register market-gate rules, populate metrics, calculate pass/fail, or
  start market evidence collection. The next stage is a separate controlled
  handoff.
- Missing/extra/unknown candidate IDs, empty clusters, missing evidence,
  incomplete evidence union, uncovered relevant candidates, duplicate terms,
  invalid intent or bounds, semantic extra fields, cross-batch/plan/prior
  digest mismatch, tampered artifacts, path traversal, ancestor symlink, output
  collision, malformed JSON, or duplicate keys must fail closed. No output
  directory may remain and the prior checkpoint must be unchanged.
- Inspect the resulting manifest, keyword clusters, empty market template,
  receipt bytes, and every artifact size/SHA-256. A successful CLI exit is not
  market validation or purchase evidence.

This Skill does not make network requests, open pages, contact Reddit users, or
perform public search, OAuth, page review, market rules, market metrics, or
opportunity-card work.
