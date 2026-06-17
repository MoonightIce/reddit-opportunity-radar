# Demand Signal Scoring Model

This model ranks Reddit content by how likely it is to reveal a real, actionable product opportunity for an independent developer.

The score is not a truth claim. It is a triage tool that decides what deserves human review first.

## Scoring Dimensions

| Dimension | Weight | What it captures | Strong evidence |
| --- | ---: | --- | --- |
| Pain intensity | 3 | Frustration, urgency, repeated annoyance, emotional cost | "hate", "nightmare", "waste of time", "so tired of" |
| Frequency | 2 | More than one person engaging with or repeating the issue | 20+ comments, multiple users describing same workaround |
| Alternative dissatisfaction | 2 | Existing tools are too expensive, bloated, missing a feature, or hard to use | "too expensive", "overkill", "clunky", "doesn't work" |
| Paying signal | 2 | User already pays, mentions budget, invoice, subscription, or willingness to pay | "pay for", "paid", "subscription", "worth it" |
| Feasibility | 2 | The problem can plausibly become a small website, automation, checklist, dashboard, form, or reminder tool | "spreadsheet", "template", "dashboard", "automation" |
| Niche focus | 1 | The user context is specific enough to support focused positioning | "bookkeeper", "seller", "teacher", "therapist", "merchant" |
| Evidence quality | 2 | The post has enough public context to inspect and cite later | Original URL, clear title/body, 50+ score, usable comments |
| Workflow signal | 1 | The pain is tied to repeated operational behavior | "manual", "copy paste", "tracking", "follow up" |
| Urgency | 2 | The pain happens on a deadline or recurring cadence | "daily", "every week", "deadline", "urgent" |
| Negative filter | -3 | Content likely to be low-value for product discovery | "meme", "giveaway", "homework", "hiring", "joke" |

## Recommendation Thresholds

| Recommendation | Score | Meaning | Action |
| --- | ---: | --- | --- |
| `review-now` | 10+ | Strong enough to inspect manually in the current batch | Read thread, save evidence, consider opportunity card |
| `watch` | 6-9 | Potential signal, but needs corroboration | Keep for clustering or future recurrence |
| `ignore` | < 6 | Not enough product-discovery value | Drop unless later evidence repeats |

## High-Opportunity Pattern

A strong signal usually includes at least four of these:

- a concrete user persona
- a recurring workflow
- a manual workaround
- an unsatisfying existing tool
- an emotional pain phrase
- a paying or budget signal
- enough detail to imagine a narrow MVP

Example pattern:

> A bookkeeper says they chase clients every month for missing documents, currently track it in a spreadsheet, hate the reminder process, and would pay for a simpler client request portal.

This should be `review-now`.

## Medium-Opportunity Pattern

A medium signal has a concrete workflow but weak evidence or unclear payment intent.

Example:

> A seller asks for an inventory template because their current process is messy.

This should usually be `watch` until similar posts repeat.

## Low-Opportunity Pattern

A weak signal is popular but not actionable.

Example:

> A broad rant about productivity apps being bad without a specific workflow, persona, or current workaround.

This should usually be `ignore`.

## Counterexamples

These should not be treated as good opportunities even when engagement is high:

- Viral complaint posts with no concrete workflow.
- Generic "what app should I build?" discussions.
- Posts asking for medical, legal, or financial conclusions.
- One-off troubleshooting without repeated pain.
- Job search, hiring, resume, homework, or classroom assignment threads.
- Memes, jokes, giveaways, self-promotion, or showcase posts.
- Threads where the only clear need is for human professional services rather than software.

## Manual Review Rules

Human review should answer:

1. Who exactly has the problem?
2. What are they doing today?
3. Why is the current workaround painful?
4. Do they already pay money or spend meaningful time?
5. Could a solo developer ship a focused first version in 1-2 weeks?
6. What evidence URL should be preserved?

If at least four answers are strong, convert the signal into an opportunity card.

