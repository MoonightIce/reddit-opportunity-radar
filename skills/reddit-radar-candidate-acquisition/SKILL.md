---
name: reddit-radar-candidate-acquisition
description: "Route approved Reddit candidate discovery through the Radar CLI using manual input, approved OAuth search, or a controlled public-search receipt; stop at explicit waiting states and do not perform page review or semantic clustering."
---

# Reddit Radar Candidate Acquisition

Use this skill when a user wants to acquire Reddit candidate records for a configured
batch. It is a thin orchestration layer over the repository's typed Python CLI; the
CLI remains the authority for schemas, provenance, deduplication, exclusions,
digests, path safety, and waiting/failed state semantics.

## Operating boundary

- Use only the fixed commands in the command matrix below. Do not accept, construct,
  or forward arbitrary commands, argv, URLs, channel names, query text, or provider
  options. The plan is the only source of queries and channel configuration.
- Do not call the network from this Skill. OAuth execution is delegated to the
  existing Radar adapter and is allowed only when its environment credential Gate
  passes. Public Web Search is receipt-only: this Skill may prepare the CLI waiting
  stage and import a separately supplied, plan-bound receipt, but it does not search
  the web or turn snippets into candidates.
- Do not put tokens, private machine paths, long post/comment bodies, or credentials
  in a prompt, receipt, or artifact. Candidate summaries remain the CLI-enforced
  short projection.
- Do not edit an existing stage in place. Every `run` or `continue` publishes a new
  output directory after the CLI's atomic and symlink/path checks. Never treat exit 0
  as acceptance: inspect the published `stage-manifest.json` and its obligations.
- This Skill stops at `waiting_for_page_review`. It does not perform page review,
  keyword meaning, clustering, market evidence, validation, or opportunity claims.

## Route selection

Select one of the three configured channels, or a deliberate combination of them,
from the user's requested acquisition method. Reject unknown channels before
invoking the CLI. Prefer a combined plan when records from multiple channels belong
to the same batch so canonical deduplication can retain all discovery references.

Read [references/channel-contracts.md](references/channel-contracts.md) when choosing
a route or interpreting a waiting state. It contains the maintained channel matrix,
not a second schema or Gate implementation.

## Fixed CLI orchestration

Use placeholders for paths and identifiers; resolve them to the user's explicit
workspace locations only at invocation time.

1. Publish the plan from the repository source configuration:

   ```bash
   python3.11 -m src.reddit_radar.cli discover plan \
     --sources <sources.json> \
     --batch-id <batch-id> \
     --channels <manual-import[,reddit-oauth-search][,public-web-search-receipt]> \
     --country <country> \
     --locale <locale> \
     --output-dir <new-plan-dir>
   ```

   Omit only optional flags supported by the current CLI. The output directory must
   be new; preserve the published `plan.json` and `manifest.json` as the immutable
   plan input.

2. Execute the selected plan in a new directory:

   ```bash
   python3.11 -m src.reddit_radar.cli discover run \
     --plan-dir <published-plan-dir> \
     [--manual-input <csv-or-json>] \
     --output-dir <new-run-dir>
   ```

   `--manual-input` is permitted only for a plan containing `manual-import` and is
   a typed CSV/JSON file. If manual input is absent, preserve the CLI's explicit
   `waiting_for_manual_input` result; do not invent fields or candidate summaries.
   OAuth uses only the process environment's approved bearer-token lookup. Never
   add a token argument or write the token to disk. Missing credentials must remain
   a structured waiting checkpoint with zero adapter calls.

3. For a public-search checkpoint, give the external reviewer/provider the generated
   `public-web-search-template.json`. The Radar CLI does not fetch public pages. Once
   a valid receipt has been produced outside this Skill, import it only through the
   fixed continuation seam:

   ```bash
   python3.11 -m src.reddit_radar.cli discover continue \
     --run-dir <prior-run-dir> \
     --receipt-kind public-web-search \
     --receipt <public-web-search-receipt.json> \
     --output-dir <new-run-dir>
   ```

   The receipt must be plan/query/batch bound and is validated by the CLI. Do not
   change its query, URL, subreddit, source, or status fields to make it pass.

4. After every command, read the new `stage-manifest.json`. Report `state`,
   `waiting_for`, `required_next_steps`, per-channel/query counts, and the artifact
   paths/digests. If any obligation remains, stop at that checkpoint and follow only
   the fixed next command named by the manifest. If the stage is waiting for page
   review, hand off the page-review receipt; do not consume it in this Skill.

## Failure and handoff rules

A non-zero CLI exit, failed adapter contract, tampered prior artifact, invalid path,
duplicate output directory, missing credential, missing manual input, or malformed
receipt is evidence of a closed failure/waiting boundary. Preserve the prior
published stage and report the exact safe next step; never retry by broadening the
plan or bypassing the CLI. Empty discovery is not a success claim: retain the
manifest's `expand_query_plan` obligation when the CLI emits it.

The resulting candidate set is still unreviewed evidence. `review_status=pending`,
`access_status=unknown`, and the explicit `waiting_for_page_review` state must not
be upgraded by this Skill. Public search and Reddit popularity are not purchase
validation.
