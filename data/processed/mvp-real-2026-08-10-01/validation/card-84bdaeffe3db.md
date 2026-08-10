# Validation Pack: r/freelance: invoicing

- Pack: `pack-card-84bdaeffe3db`
- Card: `card-84bdaeffe3db`
- Cluster: `cluster-67ef063b7971`
- Action: `validate`
- Batch: `mvp-real-2026-08-10-01`
- Status: `planned`

## Direction

- Target user: r/freelance
- Suspected buyer: Independent freelancer, consultant, or small agency owner responsible for invoices and payment follow-up.
- Repeated workflow: invoicing
- Core pain: R/Freelance repeatedly report friction in invoicing.
- Current workaround: client and form and manual and spreadsheet
- Alternatives: Current manual process, Existing workflow tool
- Unmet need: A focused way to reduce invoicing and time waste.
- MVP hypothesis: A narrow invoicing workflow for r/freelance can be validated before building a broader platform.

## Evidence

- https://www.reddit.com/r/freelance/comments/dzy17r/how_do_you_keep_track_of_all_your_projects (freelance)
  - Summary: A freelancer tracks stages, client information, deadlines, tasks, and invoices across active projects, using a spreadsheet and separate task tools.
  - Channel/query: public-web-search / site:reddit.com/r/freelance "projects" "deadlines" "spreadsheet"
  - Signal: {'total': 11, 'matches': {'paying_signal': ['invoice'], 'feasibility': ['spreadsheet', 'form'], 'niche_focus': ['client'], 'workflow_signal': ['spreadsheet', 'client'], 'urgency': ['deadline']}, 'recommendation': 'review-now'}
  - Why selected: Selected as a high-signal independent example of the invoicing workflow.
- https://www.reddit.com/r/freelance/comments/1c07p9a/any_monthtomonth_freelancers_use_a_spreadsheet (freelance)
  - Summary: Project deadlines move and change expected cash flow; the freelancer maintains a spreadsheet that combines project tracking, invoices, and outstanding payments.
  - Channel/query: public-web-search / site:reddit.com/r/freelance "track" clients projects spreadsheet
  - Signal: {'total': 8, 'matches': {'paying_signal': ['invoice'], 'feasibility': ['spreadsheet'], 'workflow_signal': ['spreadsheet', 'tracking'], 'urgency': ['deadline']}, 'recommendation': 'watch'}
  - Why selected: Selected as a high-signal independent example of the invoicing workflow.
- https://www.reddit.com/r/freelance/comments/1osnpex/how_do_you_keep_your_freelance_finances_in_order (freelance)
  - Summary: A freelancer uses a spreadsheet and finance tools with regular checks to manage recurring invoices, cash flow, and late payments; the workaround remains partly manual.
  - Channel/query: public-web-search / site:reddit.com/r/freelance track clients spreadsheet project tracking
  - Signal: {'total': 6, 'matches': {'paying_signal': ['invoice'], 'feasibility': ['spreadsheet'], 'workflow_signal': ['spreadsheet', 'manual']}, 'recommendation': 'watch'}
  - Why selected: Selected as a high-signal independent example of the invoicing workflow.
- https://www.reddit.com/r/freelance/comments/qm5omp/steps_when_a_client_is_late_on_payment (freelance)
  - Summary: A copywriter is at the end of Net 30 without payment and asks when to remind, whether to pause work, and how to handle the late-invoice process.
  - Channel/query: public-web-search / site:reddit.com/r/freelance/comments (invoice OR invoicing OR "late payment") (reminder OR spreadsheet OR manual)
  - Signal: {'total': 4, 'matches': {'paying_signal': ['invoice'], 'niche_focus': ['client'], 'workflow_signal': ['client']}, 'recommendation': 'ignore'}
  - Why selected: Selected as a high-signal independent example of the invoicing workflow.

## Counterevidence and risks

- Generic invoicing tools already compete for this workflow. (ref: cluster-67ef063b7971)
- Payment and collection language can cross legal or contractual boundaries. (ref: cluster-67ef063b7971)
- Payment-platform permissions and data handling may constrain integrations. (ref: cluster-67ef063b7971)

## Validation questions

1. How often do overdue invoices require follow-up in a typical month?
2. Which invoice-status fields and reminder steps are tracked manually today?
3. Would the participant try a two-week reminder rehearsal without automatic payment collection?
4. Which invoicing tool is already paid for, and what gap remains?

## Planned experiment

- Type: problem interviews plus opt-in landing-page or concierge reminder rehearsal
- hypothesis: Freelancers and small agencies will confirm recurring late-invoice follow-up and opt into a narrow reminder workflow without automatic collection.
- audience: Independent freelancers, consultants, and small agency owners who own invoice follow-up.
- recruitment_channel: ['Opt-in freelancer communities', 'referrals from independent consultants']
- steps: ['Run five consented interviews about overdue frequency, reminder cadence, and current paid tools.', 'Present a lightweight value proposition or manual reminder script to opt-in participants.', 'Rehearse a two-week status-only concierge flow; do not connect payment accounts or send messages automatically.', 'Record direct commitments, paid alternatives, and objections; stop at any legal or privacy boundary.']
- timebox_days: 14
- sample_size: {'problem_interviews': 5, 'concierge_or_landing_page_participants': 5}
- success_metrics: ['At least 3 of 5 interviews confirm monthly overdue follow-up.', 'At least 2 participants accept a two-week opt-in rehearsal.']
- cost_time_boundary: Two weeks and no more than 10 person-hours; no paid ads, automatic payment collection, or payment-account integration.

## Pass criteria

- interviewees confirming monthly overdue follow-up: >= 3/5; evidence: timestamped consented interview notes
- participants willing to provide an anonymized invoice-status workflow: >= 2/5; evidence: explicit opt-in without invoice documents or account credentials
- participants accepting a two-week reminder rehearsal: >= 2/5; evidence: written opt-in and rehearsal log
- participants naming a paid substitute, budget, or payment commitment: >= 1/5; evidence: direct statement or payment behavior, not Reddit popularity

## Fail criteria

- interviews confirming monthly overdue follow-up: < 3/5; evidence: complete interview tally
- participants accepting a two-week reminder rehearsal: < 2/5; evidence: opt-in or refusal log

## Stop conditions

- the proposed flow would automatically debit, threaten, or pursue a payment: == true; evidence: stop and remove that behavior from scope
- a participant requests payment credentials or sensitive invoice documents to be stored: == true; evidence: stop the rehearsal and retain no such data

## Distribution channels

- {'channel': 'freelancer and independent-consultant communities', 'mode': 'public opt-in call for participants', 'authorization': 'moderator and participant permission required', 'reddit_outreach': 'no unsolicited Reddit messages'}
- {'channel': 'consultant referrals and opt-in newsletter placements', 'mode': 'consented referral', 'authorization': 'participant opt-in required', 'reddit_outreach': 'not used'}

## Compliance and platform dependencies

- Do not automate collection, threaten non-payment consequences, or present legal or debt-collection advice.
- Do not connect payment accounts, store payment credentials, or ingest invoice documents in this planned rehearsal.
- Use only public or consented opt-in recruitment; do not scrape or privately message Reddit users without permission.

## Willingness-to-pay boundary

Only a direct interview statement, explicit commitment to a trial, existing paid substitute, budget, or payment behavior counts as willingness-to-pay evidence; Reddit score, comments, and heat do not.

## Next step

Prepare the consented interview script and a non-automated reminder concept; recruit only opt-in participants and do not contact Reddit users without permission.

## Traceability

- {'review_decision_id': 'card-84bdaeffe3db', 'card_id': 'card-84bdaeffe3db', 'cluster_id': 'cluster-67ef063b7971', 'source_batch_id': 'mvp-real-2026-08-10-01', 'card_source': 'opportunity_cards.json', 'review_source': 'review/review-decisions.json', 'review_summary_source': 'review/review-summary.json'}

This pack is planned only. No experiment has been executed.
