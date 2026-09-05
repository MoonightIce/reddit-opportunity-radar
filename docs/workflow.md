# Reddit Opportunity Radar Workflow

## Daily Flow

1. Collect candidate Reddit links from configured search queries, RSS feeds, manual review, or approved API calls.
2. Normalize each candidate into a common record with title, URL, subreddit, source, score, comment count, text summary, and collection time.
3. Apply keyword and metadata scoring.
4. Generate a Markdown report with the highest-scoring candidates.
5. Human reviewer marks each candidate as `keep`, `watch`, or `discard`.

## Weekly Flow

1. Review all `keep` candidates.
2. Cluster them into opportunity themes.
3. Create or update opportunity cards.
4. Run the mandatory market-validation Gate for any theme that might advance toward an MVP.
5. Decide whether any market-validated theme deserves a validation task in Linear.
6. Tune source lists and scoring rules.

## Mandatory Market-Validation Gate

Reddit discovery and market validation are separate stages. Reddit can establish
that people repeatedly describe a workflow, workaround, or unmet need; it cannot
establish search-market size or commercial intent.

After Reddit screening and before any `prototype`, MVP issue, or MVP project
decision, validate every candidate keyword cluster with all four fields below:

1. monthly search volume
2. keyword difficulty (KD)
3. cost per click (CPC)
4. manually reviewed SERP commercial intent

Use `templates/market-validation.md` for the record. Every metric must include
the exact keyword, provider, country/database, device, currency where relevant,
and observation date. SERP review must record the query, locale, top-result
composition, visible ads when available, commercial landing pages, and the
reviewer's intent classification.

The Gate status is one of:

- `pending`: Reddit screening is complete but one or more market fields have not
  been checked.
- `unverifiable`: an attempted check was blocked by quota, access, or unavailable
  data.
- `failed`: the complete evidence does not meet the direction's preregistered
  market threshold.
- `passed`: all four fields are present and the preregistered threshold is met.

Only `passed` may advance to `prototype` or any MVP work. `pending`,
`unverifiable`, and `failed` must remain at `collect-more-evidence`, `validate`,
or `discard`. Do not substitute Reddit post counts, upvotes, Google Trends
relative indices, related-keyword totals, or guessed values for a missing
search-volume, KD, or CPC field.

There is no universal minimum search volume. Before looking up the metrics,
preregister the target market, business model, keyword set, and pass/fail
threshold. A B2C SEO direction and a high-value B2B long-tail direction may use
different thresholds, but the rationale and rule must be written before the
result is known.

## First Real-Data Validation Milestone

Use the first milestone to move from sample data to a repeatable real-data loop.

Target batch:

- 30-80 reviewed Reddit candidate links.
- 5 priority subreddits: `smallbusiness`, `freelance`, `bookkeeping`, `shopify`, and `EtsySellers`.
- 5-10 generated opportunity cards, or a written note explaining why the batch did not produce enough qualified cards.
- 1-3 candidate directions selected for validation, only after manual review.

Review trigger:

- Run a review every week, or after 80-120 new candidate records, whichever comes first.
- Do not advance a direction to MVP work until both the Reddit evidence rules
  and the mandatory market-validation Gate in
  `docs/review-and-selection-process.md` are met.

Linear update checklist:

- Candidate count collected this period.
- Number of `review-now` and `watch` cards.
- Top candidate directions and their evidence counts.
- Scoring or template issues found during review.
- Blockers around Reddit access, data quality, or compliance.

## Evidence Rules

- Keep the original Reddit URL for every signal.
- Prefer short summaries over storing large comment bodies.
- Do not treat upvotes alone as evidence of willingness to pay.
- Preserve uncertainty: mark items as leads until manually verified.
