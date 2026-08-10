# Validation Pack: r/bookkeeping: document chasing

- Pack: `pack-card-f4e6f1ed0402`
- Card: `card-f4e6f1ed0402`
- Cluster: `cluster-2fecf611f5f9`
- Action: `validate`
- Batch: `mvp-real-2026-08-10-01`
- Status: `planned`

## Direction

- Target user: r/bookkeeping
- Suspected buyer: Small bookkeeping practice owner or operations lead responsible for monthly client document collection.
- Repeated workflow: document_chasing
- Core pain: R/Bookkeeping repeatedly report friction in document chasing.
- Current workaround: client and dashboard and form and manual
- Alternatives: Current manual process, Existing workflow tool
- Unmet need: A focused way to reduce document chasing and coordination gap+time waste.
- MVP hypothesis: A narrow document chasing workflow for r/bookkeeping can be validated before building a broader platform.

## Evidence

- https://www.reddit.com/r/Bookkeeping/comments/1chop8d/tracking_reconciliation (bookkeeping)
  - Summary: A bookkeeper tracks many clients in Excel while waiting for statements and reports, then sends manual reminders before reconciliation can finish.
  - Channel/query: public-web-search / site:reddit.com/r/bookkeeping client documents portal reminder
  - Signal: {'total': 9, 'matches': {'feasibility': ['reminder'], 'niche_focus': ['client', 'bookkeeper'], 'workflow_signal': ['manual', 'tracking', 'reminder', 'client', 'report']}, 'recommendation': 'watch'}
  - Why selected: Selected as a high-signal independent example of the document chasing workflow.
- https://www.reddit.com/r/Bookkeeping/comments/1lxx737/how_are_you_handling_receipt_chaos_from_clients (bookkeeping)
  - Summary: Bookkeepers describe clients sending receipts in inconsistent batches and formats; missing documents lead to reminders, manual patching, and reconciliation work.
  - Channel/query: public-web-search / site:reddit.com/r/bookkeeping/comments ("missing documents" OR receipts OR "client documents") (chasing OR reminders OR manual)
  - Signal: {'total': 9, 'matches': {'feasibility': ['reminder', 'form'], 'niche_focus': ['client', 'bookkeeper'], 'workflow_signal': ['manual', 'reminder', 'client']}, 'recommendation': 'watch'}
  - Why selected: Selected as a high-signal independent example of the document chasing workflow.
- https://www.reddit.com/r/Bookkeeping/comments/1hcsvqs/how_much_do_you_scrutinize_your_clients (bookkeeping)
  - Summary: A bookkeeper sends long transaction spreadsheets for receipt and expense clarification, but clients ignore them; a weekly form and targeted requests are used as a workaround.
  - Channel/query: public-web-search / site:reddit.com/r/bookkeeping/comments (receipts OR "client documents") (chasing OR follow-up OR spreadsheet)
  - Signal: {'total': 8, 'matches': {'feasibility': ['spreadsheet', 'form'], 'niche_focus': ['client', 'bookkeeper'], 'workflow_signal': ['spreadsheet', 'client']}, 'recommendation': 'watch'}
  - Why selected: Selected as a high-signal independent example of the document chasing workflow.
- https://www.reddit.com/r/Bookkeeping/comments/10rdfv9/storing_clients_documents (bookkeeping)
  - Summary: A bookkeeper maintains nested folders for statements, receipts, invoices and tax documents, and questions whether the organization effort can be made more efficient.
  - Channel/query: public-web-search / site:reddit.com/r/bookkeeping/comments ("missing documents" OR receipts OR "client documents") (chasing OR reminders OR manual)
  - Signal: {'total': 5, 'matches': {'paying_signal': ['invoice'], 'niche_focus': ['client', 'bookkeeper'], 'workflow_signal': ['client']}, 'recommendation': 'ignore'}
  - Why selected: Selected as a high-signal independent example of the document chasing workflow.
- https://www.reddit.com/r/Bookkeeping/comments/1vi9jzd/solutions_for_monthly_client_document_and_task (bookkeeping)
  - Summary: An accounting firm loses time when monthly statements arrive late or disappear in email; it needs a dashboard for missing documents, task status, and readiness for reconciliation.
  - Channel/query: public-web-search / site:reddit.com/r/bookkeeping/comments ("missing documents" OR receipts OR "client documents") (chasing OR reminders OR manual)
  - Signal: {'total': 5, 'matches': {'feasibility': ['dashboard'], 'niche_focus': ['client'], 'workflow_signal': ['tracking', 'client']}, 'recommendation': 'ignore'}
  - Why selected: Selected as a high-signal independent example of the document chasing workflow.

## Counterevidence and risks

- Client financial and identity data must not be copied into the MVP; only request status should be tracked. (ref: cluster-2fecf611f5f9)
- Existing portals and accounting SaaS may already cover reminders for some practices. (ref: cluster-2fecf611f5f9)
- The MVP must not provide accounting advice or infer document contents. (ref: cluster-2fecf611f5f9)

## Validation questions

1. How many client document requests recur in a typical month, and which statuses are hardest to track?
2. Which reminder and matching steps are currently done by email, spreadsheet, or portal?
3. Would the practice provide an anonymized request-status workflow for an opt-in two-week trial?
4. What current portal or accounting tool is paid for, and what remains manual?

## Planned experiment

- Type: problem interviews plus opt-in concierge document-request tracker rehearsal
- hypothesis: Small bookkeeping practices will confirm recurring monthly chasing and test a status-only reminder flow without sharing original documents.
- audience: Small bookkeeping practice owners or operations leads who manage monthly client requests.
- recruitment_channel: ['Opt-in professional bookkeeping communities', 'referrals from bookkeeping operators']
- steps: ['Run five consented problem interviews using a script focused on frequency, status, and current tools.', 'Ask up to three practices to provide anonymized request-status examples only.', 'Rehearse a two-week concierge tracker for request status and reminders; do not ingest documents.', 'Record metric evidence and stop if any participant asks to share source files.']
- timebox_days: 14
- sample_size: {'problem_interviews': 5, 'concierge_practices': 3}
- success_metrics: ['At least 3 of 5 interviews confirm monthly recurring chasing.', 'At least 2 of 3 practices opt into the status-only rehearsal.']
- cost_time_boundary: Two weeks and no more than 12 person-hours; use manual spreadsheets or a local status log, with no document storage or paid acquisition.

## Pass criteria

- interviewees confirming monthly recurring document chasing: >= 3/5; evidence: timestamped consented interview notes
- practices willing to provide an anonymized request-status workflow: >= 2/5; evidence: explicit opt-in recorded without source documents
- practices accepting a two-week status-only rehearsal: >= 2/3; evidence: written opt-in and rehearsal log
- participants naming a paid alternative or explicit budget: >= 1/5; evidence: direct interview statement with tool or budget reference

## Fail criteria

- interviews confirming monthly recurrence: < 3/5; evidence: complete interview tally
- practices accepting a status-only rehearsal: < 2/3; evidence: opt-in or refusal log

## Stop conditions

- a participant requires original financial or identity documents to be stored: == true; evidence: stop the rehearsal and delete any transient copy
- the workflow requires accounting advice or regulated interpretation: == true; evidence: stop and do not extend the product scope

## Distribution channels

- {'channel': 'professional bookkeeping communities', 'mode': 'public opt-in call for participants', 'authorization': 'moderator and participant permission required', 'reddit_outreach': 'no unsolicited Reddit messages'}
- {'channel': 'bookkeeping operator referrals', 'mode': 'consented referral', 'authorization': 'participant opt-in required', 'reddit_outreach': 'not used'}

## Compliance and platform dependencies

- Do not store client documents, financial account numbers, identity data, or document contents.
- Do not provide accounting, tax, or other regulated professional advice.
- Use only public or consented opt-in recruitment; do not scrape or privately message Reddit users without permission.

## Willingness-to-pay boundary

Only a direct interview statement, explicit commitment to a trial, existing paid substitute, budget, or payment behavior counts as willingness-to-pay evidence; Reddit score, comments, and heat do not.

## Next step

Prepare the consented interview script and recruit only opt-in bookkeeping operators; do not contact Reddit users without permission.

## Traceability

- {'review_decision_id': 'card-f4e6f1ed0402', 'card_id': 'card-f4e6f1ed0402', 'cluster_id': 'cluster-2fecf611f5f9', 'source_batch_id': 'mvp-real-2026-08-10-01', 'card_source': 'opportunity_cards.json', 'review_source': 'review/review-decisions.json', 'review_summary_source': 'review/review-summary.json'}

This pack is planned only. No experiment has been executed.
