# Reddit Opportunity Radar

Reddit Opportunity Radar is a lightweight local workflow for continuously finding, scoring, and reviewing Reddit content that may reveal real user pain points, niche feature requests, and indie-product opportunities.

The first version intentionally uses a hybrid discovery model:

- search/RSS/manual URL collection for broad discovery
- official Reddit API access only where approved and needed
- human review as the final gate before an item becomes a product opportunity

## Current Scope

- Maintain target subreddit and query configuration.
- Collect candidate Reddit links from manual and future automated sources.
- Score posts by pain, frequency, alternative dissatisfaction, paying signal, feasibility, niche focus, and evidence quality.
- Produce daily or weekly Markdown review reports.
- Preserve links and evidence for manual verification.

## Not In Scope Yet

- Large-scale scraping.
- Training models on Reddit content.
- Automated outreach to Reddit users.
- Full dashboard UI.
- Unapproved commercial use of Reddit data.

## Project Layout

```text
config/                 Source lists and scoring rules
data/                   Local raw and processed records
docs/                   Decisions, discussions, and workflow notes
reports/                Generated review reports
src/reddit_radar/       CLI and scoring code
tests/                  Focused tests for scoring and parsing
```

## Quick Start

```bash
python3.11 -m src.reddit_radar.cli init-data
python3.11 -m src.reddit_radar.cli run-mvp \
  --input data/raw/sample_candidates.json \
  --batch-id sample-batch \
  --output-dir /tmp/reddit-radar-sample-batch \
  --limit 10
```

The new MVP writes one self-contained batch directory with normalized and
scored candidates, clusters, opportunity cards, a manifest, report, and review
notes. The output directory must not already exist.

To add a manual Reddit candidate:

```bash
python3 -m src.reddit_radar.cli add-candidate \
  --title "Example pain point" \
  --url "https://reddit.com/r/example/comments/..." \
  --subreddit "smallbusiness" \
  --text "Short summary of the pain and current workaround" \
  --score 42 \
  --comments 18
```

Then run:

```bash
python3.11 -m src.reddit_radar.cli run-mvp \
  --input data/raw/candidates.json \
  --batch-id reviewed-batch-01 \
  --output-dir /tmp/reddit-radar-reviewed-batch-01 \
  --limit 10 \
  --require-real-data
```

`--require-real-data` applies the default 80-120 candidate gate. Use
`--minimum-count` and `--maximum-count` only for explicit isolated fixtures or
controlled tests; they do not turn a fixture into real-data acceptance.

The older `score`, `cards`, and report helpers remain available for compatibility,
but the batch `run-mvp` command is the primary MVP path.

The normalized candidate contract is documented in
`templates/candidate.schema.json`; the runtime accepts legacy rows in
non-real-data mode but marks missing provenance so the real-data gate rejects
them.

The offline discovery seam is driven by a published plan and never interprets
page meaning in Python. A candidate receives the stable
`cand_<sha256(canonical Reddit URL)>` identity during normalization. A run with
accepted candidates stops at `waiting_for_page_review` and publishes
`page-review-template.json`; consume a human receipt into a new directory with:

```bash
python3.11 -m src.reddit_radar.cli discover plan \
  --sources config/sources.json \
  --batch-id <batch-id> \
  --output-dir /tmp/reddit-radar-plan

python3.11 -m src.reddit_radar.cli discover run \
  --plan-dir /tmp/reddit-radar-plan \
  --manual-input <manual.csv-or-json> \
  --output-dir /tmp/reddit-radar-discovery

python3.11 -m src.reddit_radar.cli discover continue \
  --run-dir /tmp/reddit-radar-discovery \
  --receipt-kind page-review \
  --receipt <page-review-receipt.json> \
  --output-dir /tmp/reddit-radar-page-reviewed
```

The page-review receipt must cover every candidate exactly once using only the
closed access/review/relevance status combinations. A successful page review
publishes `keyword-cluster-template.json`; keyword, intent, and pain meaning
remain human or Skill-provided inputs, not CLI guesses.

After a human or approved Skill supplies a closed keyword-cluster receipt, import
it with the same controlled continuation seam:

```bash
python3.11 -m src.reddit_radar.cli discover continue \
  --run-dir /tmp/reddit-radar-page-reviewed \
  --receipt-kind keyword-cluster \
  --receipt <keyword-cluster-receipt.json> \
  --output-dir /tmp/reddit-radar-keyword-clusters
```

The receipt must reference only relevant reviewed candidates from the template.
The CLI computes stable cluster IDs and publishes an empty-slot
`market-evidence-template.json`; it does not infer keyword meaning or collect
market metrics. Before importing any market metrics, register an explicit
typed rules receipt:

```bash
python3.11 -m src.reddit_radar.cli discover continue \
  --run-dir /tmp/reddit-radar-keyword-clusters \
  --receipt-kind market-gate-rules \
  --receipt <market-gate-rules-receipt.json> \
  --output-dir /tmp/reddit-radar-market-ready
```

This records thresholds and their stable digest while keeping all market
metric slots empty; it does not compute a market pass/fail result.

Receipt `actor` fields are provenance declarations, not CLI authentication.
The CLI validates the declared shape and evidence bindings; identity
authenticity must be supplied by the controlled Skill, a Workbench
DecisionReceipt, or the calling operator. The real-batch receipts record their
Skill actors explicitly and do not claim stronger identity guarantees.

After an approved provider or human reviewer supplies one complete market
evidence receipt covering every exact keyword, import it offline:

```bash
python3.11 -m src.reddit_radar.cli discover continue \
  --run-dir /tmp/reddit-radar-market-ready \
  --receipt-kind market-evidence \
  --receipt <market-evidence-receipt.json> \
  --output-dir /tmp/reddit-radar-market-gate
```

The CLI does not contact a market provider. It computes the Gate from the
pre-registered rules, preserves the raw receipt, and publishes either a
`passed` or `failed` `market-gate.json`; both are auditable business results.

Finally, run the independent, read-only discovery acceptance check. It
re-reads the complete local evidence chain and recomputes the market Gate; it
does not contact providers. A technically valid but failed market Gate writes
an `outcome` of `rejected` and still exits successfully as a business result.

```bash
python3.11 -m src.reddit_radar.cli discover accept \
  --run-dir /tmp/reddit-radar-market-gate \
  --output /tmp/reddit-radar-discovery-acceptance.json
```

## Local Knowledge Base Link

Connect this project to a local, read-only Obsidian knowledge base without
committing a machine-specific path:

```bash
python3 -m src.reddit_radar.cli knowledge-base link \
  --path /path/to/LLM-Wiki
python3 -m src.reddit_radar.cli knowledge-base status
```

The link command requires the target directory to contain `CLAUDE.md`,
`index.md`, and `wiki/`. It creates the ignored local entry
`.local/knowledge-base`; it does not modify the knowledge base. Repeating the
command for the same target is idempotent. A valid existing symlink to another
validated target is updated, while a non-symlink entry is rejected. `status`
reports `configured`, `unconfigured`, or `invalid`; invalid configuration exits
with a non-zero status.

To import a batch of reviewed candidates from CSV or JSON:

```bash
python3 -m src.reddit_radar.cli collection-plan \
  --target-count 30 \
  --output reports/collection-plan.md

python3 -m src.reddit_radar.cli import-candidates \
  --input data/raw/candidate_import_template.csv \
  --output data/raw/candidates.json
```

The batch candidate contract uses `title`, `url`, `subreddit`, `text`, `source`,
`channel`, `original_query` or `discovery_method`, `batch_id`, `collected_at`,
`review_status`, nullable `score`, nullable `comments`, and optional nullable
`created_at`, and `access_status` (`accessible`, `unavailable`, `restricted`, or
`unknown`). `review_status` records human review; `access_status` independently
records whether the evidence page was accessible in this run. `provenance_complete` is not an import field: normalization
computes it from the explicit provenance fields and ignores any input boolean.
Each row's `batch_id` must match the `run-mvp --batch-id` value. The checked-in
CSV template is an explicitly marked synthetic placeholder and must be replaced
before any real-data run.

Clustering uses the exact subreddit as the default persona key. Only explicit
entries in `config/cluster_rules.json` under `persona_aliases` may merge persona
keys; the default configuration has no cross-workflow aliases.

To collect a small approved batch through Reddit's Data API, provide a bearer
token through the environment. The token is never written to disk by the CLI:

```bash
export REDDIT_BEARER_TOKEN="<approved-token>"

python3 -m src.reddit_radar.cli reddit-api-search \
  --subreddit bookkeeping \
  --query "client documents reminder" \
  --limit 10 \
  --output /tmp/bookkeeping-candidates.json

python3 -m src.reddit_radar.cli import-candidates \
  --input /tmp/bookkeeping-candidates.json \
  --output data/raw/candidates.json
```

API candidates intentionally store only triage fields. Review and rewrite the
`text` field into a short human summary before treating the batch as ready. OAuth
candidates remain `review_status=pending` and `access_status=unknown`; only a
human-confirmed `accessible` plus `reviewed` record can pass the real-data Gate.

The legacy `validate-candidates` command remains a lightweight compatibility
precheck. It is not the NAN-61 real-data acceptance gate; use the new
`run-mvp --require-real-data` path above for the 80-120/provenance/subreddit
checks.

```bash
python3 -m src.reddit_radar.cli validate-candidates --input data/raw/candidates.json
```

The legacy precheck expects at least 30 reviewed Reddit URLs, non-placeholder
links, and a short reviewer summary for each candidate.

After the formal structured review Gate selects 1-3 directions, prepare the
MVP validation packs:

```bash
python3.11 -m src.reddit_radar.cli prepare-validation \
  --cards data/processed/<batch-id>/opportunity_cards.json \
  --decisions data/processed/<batch-id>/review/review-decisions.json \
  --review-summary data/processed/<batch-id>/review/review-summary.json \
  --output-dir data/processed/<batch-id>/validation
```

`prepare-validation` is the formal NAN-65 path. It requires the selected card
IDs to match the passed NAN-64 review summary, keeps every pack `planned`, and
writes an atomic manifest, index, and per-card JSON/Markdown files. Experiments
are plans only: no interviews, landing page, concierge rehearsal, payment
test, or Reddit outreach is performed by this command. Reddit score, comments,
and heat never count as willingness-to-pay evidence.

The final MVP acceptance is read-only over the collection, run, review, and
validation artifacts and reruns the complete unittest suite:

```bash
python3.11 -m src.reddit_radar.cli mvp-accept \
  --collection-dir data/raw/<batch-id> \
  --run-dir data/processed/<batch-id> \
  --review-dir data/processed/<batch-id>/review \
  --validation-dir data/processed/<batch-id>/validation \
  --repo-root . \
  --output docs/acceptance/<batch-id>.json
```

It cross-checks the collection hash and real-data constraints, run output
traceability, the structured review Gate, validation packs, full test result,
and tracked clean paths. A failed acceptance exits non-zero; the optional
record is the only requested write.

## Workbench Adapter P0 status

The host-independent Adapter slice lives in
`reddit-opportunity-radar-plugin/`. It provides the local manifest, strict
process-JSONL parser, typed commands, fixed Python argv snapshots, `shell=false`,
environment allowlisting, process-group cancellation, result/artifact digest checks,
and negative security fixtures.

Probe it locally with:

```bash
./reddit-opportunity-radar-plugin/bin/radar-adapter.mjs --workbench-probe
```

Until Workbench freezes ToolDataBinding pre-dispatch, ArtifactGateway/domain-receipt
pre-transition, CapabilityRouter/PolicyEngine dispatch, JobStore/writer-lease and
declarative-view contracts, the probe intentionally reports degraded and valid job
requests fail closed. This package does not claim Workbench installation or App
integration, does not include business history, and does not perform automatic
discovery, OAuth, page review, outreach, interviews, or payment experiments.

The older helper remains available for compatibility:

```bash
python3 -m src.reddit_radar.cli review-decisions-template \
  --input data/processed/opportunity_cards.json \
  --output reports/review-decisions.json

# The legacy helper can still render a Markdown checklist:

python3 -m src.reddit_radar.cli validation-pack \
  --input data/processed/opportunity_cards.json \
  --limit 3
```

## Linear Project

Linear project: Reddit 需求洞察 Agent

The initial Linear backlog tracks:

- target subreddit and theme pool
- signal scoring model
- data access and compliance constraints
- opportunity card format
- first collection and analysis MVP
- review process for turning insights into product directions
