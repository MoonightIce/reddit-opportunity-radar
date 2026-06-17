# Review and Project Selection Process

This process turns Reddit opportunity signals into decisions about what to validate or build next.

## Weekly Review Rhythm

Run this once per week or after every batch of 80-120 candidate records.

1. Generate the latest opportunity report.
2. Review all `review-now` cards first.
3. Move strong cards into a candidate direction list.
4. Cluster similar cards into project directions.
5. Score each direction with the project direction scorecard.
6. Decide one of four actions: discard, collect more evidence, validate, or build prototype.
7. Update Linear with the chosen next action.

## Candidate Direction List

A candidate direction is broader than one Reddit post but narrower than a startup idea.

Example:

- Bad: "AI for small businesses"
- Better: "Client document request tracker for small bookkeeping practices"

Each candidate direction should include:

- target user
- repeated workflow
- current workaround
- evidence links
- suspected buyer
- MVP surface
- distribution path
- validation risk

## Project Direction Scorecard

Use `templates/project-direction-scorecard.md` for manual scoring.

Score each dimension from 0 to 3.

| Dimension | 0 | 1 | 2 | 3 |
| --- | --- | --- | --- | --- |
| Pain | vague | annoying | costly/repeated | urgent and costly |
| Feasibility | unclear | broad | narrow enough | shippable in 1-2 weeks |
| Distribution | none | generic | reachable communities | clear direct channel |
| Monetization | none | weak | plausible | already pays/has budget |
| Personal interest | low | mild | strong | you would explore deeply |
| Technical fit | poor | possible | good | strong unfair advantage |
| Evidence quality | anecdotal | 2-3 signals | repeated across sources | repeated plus clear quotes/workarounds |
| Compliance risk | high | medium-high | manageable | low |

Maximum score: 24.

## Decision Rules

| Score | Decision | Action |
| ---: | --- | --- |
| 0-8 | Discard | Archive notes, do not create product work |
| 9-13 | Collect more evidence | Add more queries/subreddits; wait for repeated signals |
| 14-18 | Validate | Create validation issue in Linear |
| 19-24 | Prototype | Create MVP project or implementation issue |

Override the score downward if:

- data access requires unapproved scraping
- the domain needs regulated professional advice
- the user cannot be reached for validation
- the MVP depends on external platform permissions

## From Opportunity Card to Linear

When a card becomes a validation task:

1. Create a Linear issue in the same project named `Validate: <direction>`.
2. Link or paste evidence URLs.
3. Include three validation questions.
4. Define a pass/fail threshold.
5. Set state to Todo.

When a direction becomes an MVP:

1. Create a new Linear project only if the direction will require multiple issues.
2. Otherwise create a single MVP issue under this project.
3. Add scope guardrails: no dashboard, no full automation, no paid product launch until validation passes.

## Pass/Fail Validation Rules

A direction passes validation when at least two are true:

- 5+ independent evidence links show the same workflow pain.
- 3+ target users confirm the workaround and pain.
- at least one user already pays for a poor substitute.
- a narrow MVP can be described in one sentence.
- a reachable distribution channel is identified.

A direction fails validation when:

- evidence is mostly generic complaint language
- target users are too broad
- the workaround is unclear
- the solution would require broad platform access or regulated advice
- willingness to pay is absent after direct validation

