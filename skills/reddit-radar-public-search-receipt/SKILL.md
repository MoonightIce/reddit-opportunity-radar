---
name: reddit-radar-public-search-receipt
description: "Hand off plan-bound public Web Search evidence and import only its validated Reddit receipt through the Radar continuation CLI; stop before page review and semantic clustering."
---

# Reddit Radar Public Search Receipt

Use this Skill only for the configured `public-web-search-receipt` channel. It
prepares a CLI waiting checkpoint and imports a separately produced receipt; it is
not a web browser, scraper, or automatic public-search collector. The published
plan, generated template, and Radar CLI are the source of truth for query scope,
limits, canonical URLs, provenance, exclusions, digests, and stage state.

## Fixed three-stage flow

1. Publish a new plan containing only the public receipt channel:

   ```bash
   python3.11 -m src.reddit_radar.cli discover plan \
     --sources <sources.json> \
     --batch-id <batch-id> \
     --channels public-web-search-receipt \
     --country <country> \
     --locale <locale> \
     --output-dir <new-plan-dir>
   ```

2. Run that immutable plan into a different new directory:

   ```bash
   python3.11 -m src.reddit_radar.cli discover run \
     --plan-dir <published-plan-dir> \
     --output-dir <new-run-dir>
   ```

   The CLI publishes `public-web-search-template.json` and should remain at
   `waiting_for_source_receipt`. If no approved external search operator/tool is
   available, stop here. Do not replace the template with a hand-built query list.

3. An authorized human or external public-search tool may use the template to
   inspect public search results and produce the fixed receipt. Import it only via
   the controlled continuation command:

   ```bash
   python3.11 -m src.reddit_radar.cli discover continue \
     --run-dir <prior-run-dir> \
     --receipt-kind public-web-search \
     --receipt <public-web-search-receipt.json> \
     --output-dir <new-continued-dir>
   ```

   `--run-dir` is read-only and the output directory must be new. Never append to
   or replace a prior stage.

## Receipt boundary

- Use exactly the template's `query_id`, query, subreddit, locale/country, and
  limit. Do not add terms, broaden subreddits, alter the region, submit a plan-
  external query, or use snippets as evidence of page access or relevance.
- The receipt is the existing `public_web_search_receipt_v1` shape: batch/plan/prior
  manifest bindings, non-empty provider, actor identity, timezone-aware
  `observed_at`, and one result list per pending query. Results contain only the
  short title, canonical Reddit thread URL, matching subreddit, and optional
  non-negative visible score/comments. Duplicate JSON keys are invalid.
- Let the CLI calculate query result/contribution counts and retain the original
  receipt bytes, size, and SHA-256 in the continued stage. Do not self-report
  accepted/reviewed/access status or a Gate result.
- Public Web Search discovery is separate from page review. Imported candidates
  remain `review_status=pending` and `access_status=unknown`; a non-empty result
  stage stops at `waiting_for_page_review`. Do not infer relevance, keywords,
  intent, pain, buyer intent, or market evidence.

## Waiting and failure semantics

- Before receipt: preserve `waiting_for_source_receipt` and its obligation.
- Empty receipt results: preserve the CLI's `expand_query_plan` obligation; empty
  is not proof that the market or workflow is absent.
- Unplanned/missing/duplicate queries, results above the QuerySpec limit, duplicate
  source record IDs, invalid Reddit URLs/subreddits/types, duplicate JSON keys,
  prior-stage tampering, digest/schema/batch/timestamp mismatch, path traversal,
  ancestor symlinks, or an existing output directory must fail closed. A repeated
  canonical URL with a different source record ID is valid receipt input: the CLI
  records that raw result as `duplicate`, increments `duplicate_count`, and keeps
  its complete discovery reference on the one canonical candidate. This is
  channel/query lineage, not a second candidate. A repeated source record ID is
  still invalid because it makes the raw receipt identity ambiguous.
  A rejected continuation publishes no next-stage directory and leaves the prior
  stage unchanged.
- On exit 0, inspect `stage-manifest.json`, `raw-discovery.jsonl`, and
  `candidates.json`. Report provider/actor without secrets, exact query coverage,
  result and candidate-contribution counts, excluded/duplicate counts,
  `required_next_steps`, and artifact digests. Exit 0 is not final acceptance.

## External-search and compliance boundary

This Skill does not perform public Web Search, login automation, OAuth, RSS/API
access, bulk page copying, or outreach. The external operator must follow the
approved public search/page-access policy and keep only the bounded receipt fields;
no long post/comment body is imported. The Skill stops before page review,
keyword-cluster receipt, market evidence, and any purchase-validation claim.
