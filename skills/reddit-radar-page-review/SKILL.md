---
name: reddit-radar-page-review
description: "Review plan-bound Reddit thread pages through an approved human or browser handoff and import only a complete, validated page-review receipt before keyword clustering."
---

# Reddit Radar Page Review

Use this Skill only when a discovery checkpoint has published
`page-review-template.json` and the next controlled handoff is page review. It
coordinates the receipt boundary; it is not a browser, scraper, semantic
classifier, or market-validation tool. The template, prior stage, and Radar CLI
are the source of truth for candidate identity, URL, region, provenance,
digests, and stage state.

## Review boundary

- An approved external browser or human reviewer must open every canonical URL
  in the template one at a time. This Skill and the Radar CLI do not make any
  network request, use login automation, use Reddit JSON/RSS/API access, or
  treat a search result/snippet as page evidence.
- If a page cannot be opened for this review, record `unavailable` or
  `restricted` with `review_status=unavailable` and `relevance=unknown`. Do not
  turn a failed open, snippet, score, or old report into `accessible` or
  `reviewed`.
- For an accessible page, write only a short summary of the page-visible
  evidence (non-empty and at most 500 characters). Do not copy long post or
  comment text. The summary may describe a recurring workflow, pain, or
  workaround only when it is visible on that page; it must not assert buyer
  intent, payment, keyword meaning, or a market Gate.
- Do not alter the template's title, canonical URL, subreddit, query, channel,
  source, batch, or discovery references. The receipt does not accept those
  fields and the CLI derives/validates them from the prior artifacts.

## Fixed receipt and import

For each template candidate, create exactly one item in a receipt with this
closed shape:

```json
{
  "schema_version": "page_review_receipt_v1",
  "batch_id": "<from stage-manifest.json>",
  "plan_digest": "<from stage-manifest.json>",
  "prior_stage_manifest_digest": "<from stage-manifest.json>",
  "reviewer": {"actor_type": "human", "actor_id": "<approved reviewer>"},
  "reviewed_at": "<timezone-aware ISO-8601>",
  "items": [
    {
      "candidate_id": "cand_<sha256 canonical Reddit URL>",
      "access_status": "accessible",
      "review_status": "reviewed",
      "relevance": "relevant",
      "summary": "<short page-visible evidence, <=500 characters>"
    }
  ]
}
```

Use only these combinations:

- `accessible` + `reviewed` + `relevant` or `irrelevant`;
- `unavailable` or `restricted` + `unavailable` + `unknown`.

The `items` list must cover every template `candidate_id` exactly once. Do not
add title, URL, subreddit, query, channel, `reviewed` booleans, keywords,
intent, pain, or Gate fields. Duplicate JSON object keys are invalid, including
keys nested under `reviewer` or any receipt object.

Import only through the fixed continuation command, using a new output
directory:

```bash
python3.11 -m src.reddit_radar.cli discover continue \
  --run-dir <page-review-checkpoint> \
  --receipt-kind page-review \
  --receipt <page-review-receipt.json> \
  --output-dir <new-output-dir>
```

The CLI validates the prior stage, template, candidate IDs, receipt bindings,
status combinations, and all artifact byte digests before publishing. It keeps
the original receipt bytes and discovery ledger in the new atomic projection;
the old stage is read-only. Inspect `stage-manifest.json`, `candidates.json`,
`keyword-cluster-template.json` when present, and every artifact descriptor
after a successful import.

## Closed outcomes

- A page-review checkpoint may originate from manual import, OAuth discovery,
  or a public Web Search receipt continuation. Do not require or recreate a
  public receipt when the prior stage is a valid manual/OAuth page checkpoint.
- A successful review with at least one `accessible` + `reviewed` + `relevant`
  candidate ends at `waiting_for_keyword_cluster_receipt` and publishes
  `keyword-cluster-template.json`. That template is only a handoff: a human or
  approved Skill must supply keyword meaning. This Skill does not create
  `primary_keyword`, variants, intent, pain statements, clusters, market
  metrics, or opportunity cards.
- If no candidate is relevant and accessible, the CLI ends at
  `waiting_for_expand_query_plan` and does not publish a keyword-cluster
  template. This is a review result, not evidence that a market is absent.
- Missing, extra, or duplicate candidate items; invalid status combinations;
  empty/overlong summaries; changed evidence fields; duplicate JSON keys;
  batch/plan/prior digest mismatch; template or prior artifact tampering;
  path traversal, ancestor symlinks, output collision, or any malformed
  artifact must fail closed. The failed continuation must leave no output
  directory and must not mutate the prior checkpoint.

Do not contact Reddit users, send messages, or claim page-review completion
without the corresponding receipt and artifact audit. Public score/comments are
discovery metadata, not evidence of willingness to pay.
