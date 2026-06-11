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

## Evidence Rules

- Keep the original Reddit URL for every signal.
- Prefer short summaries over storing large comment bodies.
- Do not treat upvotes alone as evidence of willingness to pay.
- Preserve uncertainty: mark items as leads until manually verified.

