# Single-Seed Functional Pain Validation Design

## Goal

Validate the smallest useful research loop: start from one Reddit post describing a concrete missing or broken product function, extend the search to related public evidence, and generate an opportunity card only when the pain is corroborated.

## Scope

- Research one seed post in this first run.
- Focus on functional pain such as missing automation, bulk operations, synchronization, reminders, reporting, integrations, or other concrete product capabilities.
- Exclude broad business problems such as marketing, pricing strategy, client acquisition, or general career advice unless they resolve to a specific missing function.
- Use public Reddit pages and public web search. Do not use unapproved Reddit API access or bypass access controls.

## Research Flow

1. Find one Reddit seed post with a clearly stated functional pain.
2. Record the target user, workflow, missing function, current workaround, and any dissatisfaction or payment signal.
3. Derive focused search queries from the user, workflow, and missing function.
4. Find at least three independent related posts. Evidence must not be duplicate URLs or reposts.
5. Compare the evidence for repeated pain, workflow frequency, failed alternatives, urgency, and willingness to pay.
6. Generate one opportunity card only if the evidence gate passes. Otherwise, publish a rejection note explaining which evidence was missing.

## Evidence Gate

An opportunity card requires all of the following:

- At least three independent related evidence URLs in addition to or including the seed.
- At least two sources that describe substantially the same missing function or workaround.
- A named target user and workflow.
- A concrete current workaround or existing tool limitation.
- No evidence that the result is primarily a generic complaint, promotion, hiring post, or one-off incident.

Payment intent strengthens confidence but is not mandatory for this first functional-pain validation. If absent, the card must identify payment validation as the next action.

## Output

The research result will contain:

- Seed post and derived search queries.
- Evidence table with URLs and concise notes.
- Pass or fail decision against the evidence gate.
- One opportunity card when the gate passes, including core pain, workaround, unmet need, MVP hypothesis, risks, confidence, and next validation action.

## Failure Handling

- Inaccessible pages are excluded rather than inferred.
- Weakly related results are recorded as rejected evidence and do not count toward the gate.
- If fewer than three independent sources remain, the run ends with a rejection note and no opportunity card.

## Verification

- Every cited URL must be publicly reachable during the research run.
- Evidence notes must be paraphrases grounded in the linked source.
- The final decision must explicitly check each evidence-gate condition.
