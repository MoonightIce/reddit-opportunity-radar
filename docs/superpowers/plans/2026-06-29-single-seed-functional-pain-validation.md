# Single-Seed Functional Pain Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Validate one concrete Reddit functional pain through public extension search and produce one evidence-backed opportunity card or a documented rejection.

**Architecture:** Treat one Reddit post as a seed, derive focused queries, and collect independent public Reddit evidence into a Markdown research artifact. Apply the evidence gate from the approved design before writing the final opportunity card.

**Tech Stack:** Public web search, Markdown, existing opportunity-card format.

---

### Task 1: Select The Seed

**Files:**
- Create: `reports/2026-06-29-single-seed-functional-pain-validation.md`

- [ ] Search public Reddit results for a concrete missing or broken software function.
- [ ] Open the strongest candidate and confirm the page is reachable.
- [ ] Record its target user, workflow, missing function, workaround, and source URL.

### Task 2: Extend The Evidence

**Files:**
- Modify: `reports/2026-06-29-single-seed-functional-pain-validation.md`

- [ ] Derive queries combining the target user, workflow, missing function, and workaround.
- [ ] Search for at least three independent related Reddit posts.
- [ ] Open each source and reject duplicates, inaccessible pages, promotions, and weak matches.
- [ ] Add concise paraphrased notes and direct URLs for accepted and rejected evidence.

### Task 3: Apply The Evidence Gate

**Files:**
- Modify: `reports/2026-06-29-single-seed-functional-pain-validation.md`

- [ ] Check the count of independent evidence sources.
- [ ] Check whether at least two sources describe substantially the same missing function or workaround.
- [ ] Check that the target user, workflow, and current workaround are concrete.
- [ ] Record a pass or fail decision with one line of evidence for every gate condition.

### Task 4: Produce The Outcome

**Files:**
- Modify: `reports/2026-06-29-single-seed-functional-pain-validation.md`
- Create on pass: `data/processed/single_seed_opportunity_card.json`

- [ ] If the gate passes, write one opportunity card with evidence URLs, core pain, workaround, unmet need, MVP hypothesis, risks, confidence, and next validation action.
- [ ] If the gate fails, write a rejection section naming the missing evidence and do not create a card.
- [ ] Re-open every cited URL and verify the report contains no unsupported claims.
- [ ] Run `python3 -m json.tool data/processed/single_seed_opportunity_card.json` when a card is created; expected result is valid formatted JSON.
