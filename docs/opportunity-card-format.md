# Opportunity Card Format

Opportunity cards convert Reddit signals into product-decision artifacts. They should be concrete enough to support a decision, but humble enough to preserve uncertainty.

## Files

- Markdown template: `templates/opportunity-card.md`
- JSON schema: `templates/opportunity-card.schema.json`

## Required Sections

Each opportunity card must include:

- opportunity title
- target user
- evidence links
- user voice
- core pain
- current workaround
- unmet need
- MVP hypothesis
- AI / agent / website angle
- alternatives or competitors
- risks
- validation questions
- opportunity score
- next action

## Evidence Rules

- Always keep original URLs.
- Prefer paraphrases over long quotes.
- Keep direct quotes short and only when they preserve important wording.
- Separate evidence from interpretation.
- Do not treat one viral post as enough validation.

## Next-Action Rules

Use `discard` when the evidence is weak, generic, or risky.

Use `collect-more-evidence` when the pain is plausible but not repeated.

Use `interview` when the target user is clear and there is a strong manual workaround.

Use `landing-page-test` when the value proposition is easy to explain and distribution path is plausible.

Use `prototype` when the workflow is small enough to build in 1-2 weeks.

Use `create-linear-project` only after the opportunity has multiple evidence sources and a clear MVP path.

