# NAN-63 MVP Real Run Observations

- Batch: `mvp-real-2026-08-10-01`
- Date: 2026-08-10 (Asia/Shanghai)
- Command: `python3.11 -m src.reddit_radar.cli run-mvp --input data/raw/mvp-real-2026-08-10-01/candidates.csv --batch-id mvp-real-2026-08-10-01 --output-dir data/processed/mvp-real-2026-08-10-01 --require-real-data --limit 10`
- Pipeline counts: 80 accepted candidates → 18 clusters → 10 opportunity cards
- Review queues: 3 unclassified candidates and 8 cluster/card review items
- Output gate: passed; 10 cards, allowed range 5–10, every card has at least 3 distinct evidence URLs

## Observations

1. High-volume cluster noise risk: `card-f80aec9ec852` / `cluster-082deabe3b15` is the largest accepted direction with 13 Shopify inventory members and aggregate score 42. The cluster is coherent at the primary workflow level, but terms such as inventory, stock, SKU, and spreadsheet are broad; `https://www.reddit.com/r/shopify/comments/1g3k4h1/variants_sold_per_location_report` should remain a manual validation anchor rather than being treated as buying intent.

2. Lower-score evidence can still be useful: `card-11fb670979f0` / `cluster-2e8674e31b9c` has aggregate score 9 and only 3 members, yet all three are in the EtsySellers client-follow-up direction. `https://www.reddit.com/r/EtsySellers/comments/1bod4my/how_often_does_mail_get_lost` shows why a low score should enter validation when the repeated order-status follow-up workflow is specific and evidence-qualified.

3. False-merge check: the exact primary-workflow keys kept Shopify inventory (`cluster-082deabe3b15`) separate from Shopify order tracking (`cluster-715a57c7551e`). The audit for `https://www.reddit.com/r/shopify/comments/1g3k4h1/variants_sold_per_location_report` records inventory as primary, while `https://www.reddit.com/r/shopify/comments/1hh5pei/single_fulfillment_from_multiple_shopify_sites` remains in order tracking; no direction key or card workflow contains a `+` bridge.

4. Unclassified and insufficient-evidence work remain visible: the chargeback/return thread `https://www.reddit.com/r/shopify/comments/1qhiwev/chargeback_on_returned_item` is in the 3-item unclassified queue because the configured workflow vocabulary does not yet include a sufficiently precise returns/refunds tag. Separately, `cluster-9b430dca1538` has only one member, `https://www.reddit.com/r/EtsySellers/comments/1127fnc/reporting_sales_tax`, and correctly remains rejected for insufficient distinct evidence.

5. Selection and template improvement: `cluster-715a57c7551e` contains 6 order-tracking members but is in the card-limit review queue after the top 10 cards were selected. The next iteration should make card selection explicitly diverse across subreddit and workflow, while preserving the current report-level provenance fields (subreddit, channel, query/discovery method, batch, access/review status, and signal contribution).

## Limitations

- Public score and comment counts are scoring inputs, not evidence of willingness to pay or purchase intent.
- The input passed the real-data Gate, but 3 candidates remain unclassified and 8 clusters/items remain in review queues; the output gate does not imply product validation.
- Accepted provenance is public Web Search discovery followed by direct public Reddit page review. Public subreddit search, RSS, and old.reddit attempts remain recorded as failed and are not claimed as successful provenance.
- Only short reviewer summaries and visible metadata were retained; no long post/comment body, token, synthetic/sample/placeholder data, or private machine path was written.
- NAN-64 decision work was not started.
