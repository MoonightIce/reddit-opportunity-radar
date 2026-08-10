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
4. Decide whether any theme deserves a validation task in Linear.
5. Tune source lists and scoring rules.

## First Real-Data Validation Milestone

Use the first milestone to move from sample data to a repeatable real-data loop.

Target batch:

- 30-80 reviewed Reddit candidate links.
- 5 priority subreddits: `smallbusiness`, `freelance`, `bookkeeping`, `shopify`, and `EtsySellers`.
- 5-10 generated opportunity cards, or a written note explaining why the batch did not produce enough qualified cards.
- 1-3 candidate directions selected for validation, only after manual review.

Review trigger:

- Run a review every week, or after 80-120 new candidate records, whichever comes first.
- Do not advance a direction to MVP work until the validation rules in `docs/review-and-selection-process.md` are met.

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
