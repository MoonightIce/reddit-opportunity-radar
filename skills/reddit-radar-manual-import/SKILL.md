---
name: reddit-radar-manual-import
description: "Import a user-supplied Reddit CSV/JSON batch or configured manual_links through the Radar manual-import CLI, preserving provenance and stopping at manual-input or page-review Gates."
---

# Reddit Radar Manual Import

Use this Skill only when the candidate source is an explicit `manual_links` entry in
the published plan or a regular CSV/JSON file the user explicitly supplies. It
orchestrates the existing Radar CLI; the CLI remains the authority for row typing,
canonical URLs, deduplication, exclusions, provenance, digests, path safety, and
stage state.

## Boundaries

- Do not scan directories for candidates, discover URLs, scrape pages, or make any
  network request. Do not use snippets or infer missing values.
- Do not construct shell text from a URL, row field, or untrusted path. Use only the
  two fixed CLI commands below with explicit user-provided paths and batch id.
- Do not accept arbitrary channels, commands, argv, provider options, or output
  locations. The plan must enable exactly `manual-import` for this single-channel
  Skill; an unknown/disabled channel is a plan failure.
- Do not invent `title`, `url`, `subreddit`, `text`, `source`, `channel`,
  `original_query`, `discovery_method`, `batch_id`, or `collected_at`. Preserve
  explicit `score`, `comments`, and `created_at`; unknown public metadata stays
  null/empty according to the CLI contract.
- `review_status` and `access_status` are not interchangeable. Manual discovery
  does not perform page review: candidates remain `pending`/`unknown` until a
  separate controlled review receipt is consumed.

## Accepted inputs

Choose exactly one input mode for a run:

1. **Configured manual links.** The source configuration contains validated
   `manual_links`. The published plan supplies their canonical URL, subreddit,
   query lineage, and manual provenance. Run without `--manual-input`; do not add
   replacement values for fields that the link does not provide.
2. **Explicit manual file.** The user supplies one regular CSV or JSON file. Keep
   its candidate fields explicit. At minimum, rows need the supported candidate
   identity/provenance fields (`title`, `url`, `subreddit`, `text`, `source`,
   `channel`, `original_query` or `discovery_method`, `batch_id`,
   `collected_at`, `review_status`, and `access_status`); nullable score/comment/
   created metadata may remain unknown. The CLI rejects missing, wrongly typed,
   cross-batch, excluded, or invalid rows as candidates; such rows stay in the
   raw ledger and keep the explicit `manual_input` obligation. Malformed files or
   paths fail closed without publishing a next-stage directory.

Do not combine a plan `manual_links` set with a file unless the user explicitly
intends both sources in the same batch; when combined, retain the CLI's complete
discovery references after canonical URL deduplication.

## Fixed workflow

1. Publish a new manual-only plan from the repository source configuration:

   ```bash
   python3.11 -m src.reddit_radar.cli discover plan \
     --sources <sources.json> \
     --batch-id <batch-id> \
     --channels manual-import \
     --country <country> \
     --locale <locale> \
     --output-dir <new-plan-dir>
   ```

   Preserve `plan.json` and `manifest.json` as the immutable plan bundle. Never
   edit an existing plan directory or reuse an output directory.

2. Run into a different new directory. For plan links:

   ```bash
   python3.11 -m src.reddit_radar.cli discover run \
     --plan-dir <published-plan-dir> \
     --output-dir <new-run-dir>
   ```

   For an explicit file, add only the typed option:

   ```bash
   python3.11 -m src.reddit_radar.cli discover run \
     --plan-dir <published-plan-dir> \
     --manual-input <regular-csv-or-json> \
     --output-dir <new-run-dir>
   ```

3. Read the new `stage-manifest.json`, `raw-discovery.jsonl`, and
   `candidates.json`. Report input/candidate/duplicate/excluded/invalid counts,
   the manual source/query lineage, and every `required_next_steps` obligation.
   A process exit of zero is not final acceptance.

## Closed states and handoff

- No manual links and no `--manual-input` must publish the explicit
  `waiting_for_manual_input` state with the `manual_input` obligation. Do not
  create empty fake candidates to advance it.
- A usable candidate set publishes only `waiting_for_page_review`; this is the
  handoff boundary for a separate page-review workflow. Do not consume the review
  receipt, cluster keywords, run market evidence, or claim an opportunity.
- Invalid rows and exclude matches must remain visible in the raw ledger and keep
  the manual-input waiting obligation; they must not become fake candidates. Wrong
  file types, invalid URLs, cross-batch provenance, duplicate output directories,
  path traversal, ancestor symlinks, and tampered plan artifacts must fail closed.
  The prior published directory remains the only valid checkpoint when the CLI
  rejects the operation, and no rejected next-stage directory may be left behind.
- Preserve all CLI-generated artifacts and digests. Never replace a failed or
  waiting stage in place.
