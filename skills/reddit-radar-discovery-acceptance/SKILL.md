---
name: reddit-radar-discovery-acceptance
description: Independently verify a completed Reddit Radar discovery evidence chain and classify the computed market Gate as accepted or rejected without network access.
---

# Reddit Radar Discovery Acceptance

Use this Skill only after a discovery run has reached
`stage=market_gate`, `state=ready_for_acceptance`, and
`required_next_steps=["discovery_acceptance"]`. It is a read-only evidence
verification boundary. It does not collect market data, revisit Reddit, alter
rules or receipts, or validate purchase intent.

## Fixed handoff

Run the repository's fixed CLI with a new acceptance output file:

```bash
python3.11 -m src.reddit_radar.cli discover accept \
  --run-dir <completed-market-gate-stage> \
  --output <new-discovery-acceptance.json>
```

The `run-dir` is read-only. The output must be a new file; do not overwrite an
existing output, use an absolute or `..`-escaping artifact reference, or route
through an ancestor symlink. Do not add flags, commands, network calls, or
provider credentials to this handoff. The command writes only the acceptance
receipt after staging and readback verification.

## Result semantics

There are two successful business outcomes, both with process exit code 0:

- `market-gate.json.outcome=passed` becomes acceptance `outcome=accepted`.
- `market-gate.json.outcome=failed`, including freshness failures, becomes
  acceptance `outcome=rejected`.

`accepted` means the registered market checks passed and the local evidence
chain is reproducible. It is not purchase validation, willingness-to-pay
evidence, an interview result, or product-market fit. `rejected` means the
market Gate was computed and its business checks failed; do not edit the rules,
replace the receipt, or automatically rerun the workflow to turn it into a
pass.

Schema, digest, lineage, artifact, duplicate-key, path, or Gate
recomputation failures are technical failures: the command must exit non-zero
and leave no acceptance output. Never treat exit 0 alone as proof; inspect the
written receipt's outcome and evidence digests.

## Independent verification boundary

The acceptance implementation re-reads and verifies, rather than trusting
manifest summaries:

- stage manifest schema/state, manifest digest, batch/plan/region bindings and
  closed `files`, `artifacts`, `output_artifacts`, and `input_artifacts` maps;
- every local artifact's relative path, MIME, byte size, and SHA-256;
- raw discovery records, reviewed candidates, canonical URLs, provenance and
  pre-review candidate projection;
- page-review and keyword-cluster receipts/templates, exact keyword evidence,
  cluster output, and any public-search receipt lineage;
- the market-gate-rules receipt, its archived keyword-stage and rules-stage
  market templates, the active template transition, and the computed market
  evidence receipt;
- frozen rules digest and the published `market-gate.json` checks, recomputed
  with the published `evaluated_at` and compared byte-for-byte.

The final receipt is `discovery_acceptance_v1`. It records stable source
digests, the CLI-issued timezone-aware `issued_at`, the business outcome,
checks digest, a complete local artifact descriptor index, and counts. It must
not copy long post/comment text or invent semantic conclusions.

## Operational limits

This Skill makes no network request and does not invoke public Web Search,
Reddit OAuth, a provider, page review, keyword interpretation, market evidence
collection, or opportunity-card generation. It only shows evidence already
published in the completed run. A future human or authorized workflow must
separately validate demand, buyer behavior, and willingness to pay.
