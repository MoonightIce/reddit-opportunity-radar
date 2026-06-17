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
python3 -m src.reddit_radar.cli init-data
python3 -m src.reddit_radar.cli run-mvp --input data/raw/sample_candidates.json --limit 10
```

The generated report will be written to `reports/`.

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
python3 -m src.reddit_radar.cli run-mvp --input data/raw/candidates.json --limit 10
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
