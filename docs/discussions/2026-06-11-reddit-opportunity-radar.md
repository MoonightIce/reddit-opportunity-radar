# 2026-06-11 Discussion Notes: Reddit Opportunity Radar

## Topic

Build a sustainable workflow that continuously monitors Reddit for content that may reveal real user needs, niche feature requests, and product opportunities suitable for an independent developer.

## Context

The original question was about finding real needs and niche features on Reddit for indie developers. We decided not to rush into demand discovery or product launch. The priority shifted to creating an automated, repeatable process that can keep finding and organizing Reddit content over time.

## Constraints

- Reddit content access should stay compliant with Reddit's current developer rules.
- Reddit's Data API is intended for approved developers and has rate limits.
- Reddit content should not be used for model training without explicit consent.
- The workflow should avoid large-scale scraping, automated outreach, or unverified claims.

## Options Discussed

1. Conservative compliance mode: manual or semi-automatic link collection, with the system handling classification, scoring, and notes.
2. OAuth API mode: use Reddit Data API after approval for subreddit, search, and comment retrieval.
3. Hybrid discovery mode: use search, RSS, and manual import for discovery, and use official API only for limited enrichment where approved.

## Decision

Use option 3: hybrid discovery mode.

This gives the best balance between practicality, automation, and compliance. It keeps the first version useful without depending on full API approval, while preserving a path to deeper automation later.

## Product Shape

Working name: Reddit Opportunity Radar.

The system should:

- maintain target subreddit, query, and signal configuration
- collect candidate Reddit links from manual and future automated sources
- normalize candidate records
- score posts using pain and opportunity signals
- generate daily or weekly review reports
- preserve links and evidence for human verification
- support future integration with Reddit OAuth, search APIs, RSS, and Linear

## Current Local Project Decisions

- Use a Python standard-library-first CLI.
- Keep configuration in JSON files.
- Store raw and processed local data under `data/`.
- Generate Markdown reports under `reports/`.
- Record project decisions under `docs/`.

## Linear Updates

The existing Linear project `Reddit 需求洞察 Agent` is the canonical planning location.

Existing issues already cover:

- `NAN-39`: Define target subreddit and research theme pool.
- `NAN-40`: Design demand signal scoring model.
- `NAN-41`: Research Reddit data access methods and constraints.
- `NAN-42`: Design opportunity card output format.
- `NAN-43`: Build first collection and analysis MVP.
- `NAN-44`: Establish insight review and product direction selection process.

Additional work should track:

- local project initialization
- hybrid discovery workflow spec
- GitHub remote setup
- first runnable CLI workflow
- weekly report template

## Open Questions

- Which GitHub owner/account should own the remote repository?
- Should the remote repository be public or private?
- Which discovery source should be automated first: search results, RSS, manual import, or Reddit OAuth?

## Next Actions

- Create the local project skeleton.
- Commit the initial local project.
- Configure a GitHub remote after a repository is created or a remote URL is provided.
- Update Linear with the discussion summary and next implementation issues.
- Run the sample CLI workflow to verify the local project.

