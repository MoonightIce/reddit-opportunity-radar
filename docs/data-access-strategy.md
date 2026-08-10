# Reddit Data Access Strategy

Last verified: 2026-06-26

This document compares data access options for Reddit Opportunity Radar and defines the recommended first-version approach.

## Recommendation

Use a hybrid discovery strategy:

1. Manual URL import as the default reliable path.
2. Search-query discovery for finding candidate Reddit URLs.
3. RSS or public page discovery only as lightweight candidate discovery, not bulk export.
4. Official Reddit Data API only after approved access and only for limited discovery/enrichment.
5. No browser automation for logged-in scraping unless explicitly reviewed as a separate compliance decision.

This keeps the project useful while avoiding early dependence on approved API access, commercial data contracts, or fragile scraping.

## Official Constraints

Reddit's help center says the Data API gives approved developers programmatic access to Reddit data. It also states that commercial use of Reddit developer tools and services requires Reddit permission, and product use of Reddit data for commercial purposes requires permission and a contract. Reddit also states that Data API and other APIs are subject to rate limits, and that Reddit content may not be used for model training without explicit consent.

Sources:

- Reddit Help: Developer Platform & Accessing Reddit Data  
  https://support.reddithelp.com/hc/en-us/articles/14945211791892-Developer-Platform-Accessing-Reddit-Data
- Reddit Data API Terms  
  https://redditinc.com/policies/data-api-terms
- Reddit Developer API docs  
  https://developers.reddit.com/docs/api

## Option Comparison

| Option | Stability | Compliance risk | Automation level | Notes |
| --- | --- | --- | --- | --- |
| Manual URL import | High | Low | Low | Best initial source of truth. Works even when Reddit blocks automated access. |
| Search-query discovery | Medium | Low-Medium | Medium | Good for finding candidate URLs. Store links and summaries, not large content dumps. |
| RSS/public page discovery | Medium | Medium | Medium | Useful for discovery if available, but should remain rate-limited and conservative. |
| Official Data API | High after approval | Low if approved and scoped | High | Requires approved access, OAuth identity, rate-limit handling, and commercial-use review. |
| Browser automation | Low | High | Medium | Fragile and likely to violate platform expectations if used for scraping. Avoid for MVP. |
| Third-party aggregators | Medium | Medium-High | Medium | Must check vendor permissions and source legitimacy before use. |

## Data Fields for MVP

The first version should store only the fields needed for triage:

- `title`
- `url`
- `subreddit`
- `source`
- `created_at`
- `collected_at`
- `score`
- `comments`
- short `text` or reviewer summary
- scoring `matches`
- human review status

Avoid storing large bodies of comments until the access model is approved and retention rules are defined.

## Rate and Retention Rules

- Do not attempt bulk export.
- Keep discovery batches small and reviewable.
- Store original URLs so data can be rechecked.
- Prefer summaries and metadata over copied comment bodies.
- If official API access is later revoked or discontinued, stop API use and delete cached API-derived user content as required by Reddit Data API Terms.
- Do not use Reddit content to train models unless Reddit has explicitly approved that use.

## MVP Source Order

1. `manual_links` in `config/sources.json`
2. search query results copied into local candidate records
3. optional RSS source adapter
4. official OAuth API source adapter after access approval

## Controlled Official API Path

Use this path only with an approved Reddit API bearer token.

Guardrails:

- Pass the token through `REDDIT_BEARER_TOKEN`; do not commit credentials.
- Keep each API search batch small and reviewable.
- Store only triage fields: title, Reddit URL, subreddit, score, comment count, created time, source, and a short reviewer-summary placeholder.
- Do not store full post bodies or comment threads in `data/raw/candidates.json`.
- Run `validate-candidates` before treating a batch as real data.
- Do not use Reddit data for model training.
- Stop API use if access is revoked or terms require deletion of cached API-derived user content.

Example:

```bash
export REDDIT_BEARER_TOKEN="<approved-token>"

python3 -m src.reddit_radar.cli reddit-api-search \
  --subreddit bookkeeping \
  --query "client documents reminder" \
  --limit 10 \
  --output /tmp/bookkeeping-candidates.json
```

## When to Stop and Ask

Stop for user confirmation before:

- applying for Reddit API access
- using Reddit data in a commercial or monetized product
- storing full post/comment bodies
- adding browser automation against logged-in Reddit pages
- using any third-party Reddit data provider
- sending messages or outreach to Reddit users
