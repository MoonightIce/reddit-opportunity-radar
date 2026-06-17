# Research Scope: Subreddits and Themes

This document defines the first research scope for Reddit Opportunity Radar. The goal is to keep discovery broad enough to find surprising pain points, but narrow enough that the first automated workflow can produce reviewable signals.

## Prioritization Logic

High-priority communities should satisfy most of these criteria:

- Members describe concrete workflows instead of abstract opinions.
- Pain is tied to time, money, clients, compliance, or repeated operational work.
- Existing alternatives are often spreadsheets, email, generic project management tools, or expensive vertical SaaS.
- A solo developer can plausibly build a narrow MVP.
- The problem can be validated without needing regulated advice or direct platform automation.

Medium-priority communities are useful for pattern discovery, but may contain more generic discussion or builder bias.

Low-priority communities are useful for occasional sampling, but need extra filtering because they can drift into broad advice, regulated domains, or consumer-only problems.

## High-Priority Subreddits

| Subreddit | User type | Likely pain | Opportunity shape |
| --- | --- | --- | --- |
| r/smallbusiness | Small business owners | Manual ops, reporting, reminders | Lightweight workflow and admin tools |
| r/freelance | Freelancers | Client intake, revisions, invoices | Client portal, scope tracker, payment nudges |
| r/bookkeeping | Bookkeepers | Client document chasing, monthly close | Document request tracker, client reminder workflow |
| r/realtors | Real estate agents | Lead follow-up, paperwork, CRM fatigue | Follow-up assistant, showing coordination, lightweight CRM |
| r/shopify | Ecommerce merchants | Store ops, inventory, customer support | Merchant ops utility, reporting assistant |
| r/EtsySellers | Marketplace sellers | Orders, inventory, customer messages | Seller ops dashboard, message/template workflow |
| r/Teachers | Teachers | Lesson prep, grading, parent/admin work | Planning helper, feedback templates, admin reducer |
| r/therapists | Private-practice therapists | Intake, scheduling, notes, practice admin | Intake/checklist tools, admin workflow, non-clinical helpers |

## Medium-Priority Subreddits

| Subreddit | User type | Why sample it |
| --- | --- | --- |
| r/SaaS | SaaS builders | Builder-side operational pain and B2B tool complaints |
| r/Entrepreneur | Founders | Broad business workflow pain, but noisy |
| r/indiehackers | Indie builders | Useful validation language, but maker-biased |
| r/productivity | Productivity users | Tool fatigue and workflow-system complaints |
| r/Notion | Notion users | Flexible-tool limits and automation gaps |
| r/ObsidianMD | PKM users | Plugin-sized knowledge-work opportunities |
| r/ADHD | Attention/executive-function workflows | Strong pain signals, but avoid medical claims |
| r/NoCode | No-code builders | Integration gaps and automation pain |
| r/Zapier | Automation users | Broken, expensive, or brittle automations |
| r/CustomerSuccess | CS operators | Renewals, account tracking, reporting |
| r/marketing | Marketing operators | Client approval, reporting, content workflows |
| r/socialmedia | Social managers and creators | Calendars, repurposing, approvals, analytics |

## Low-Priority Sampling Pool

| Subreddit | Use carefully because |
| --- | --- |
| r/DataAnalysis | Skews technical and broad |
| r/Excel | Good workflow clues, but many one-off formula problems |
| r/Accounting | Compliance and professional-context sensitivity |
| r/legaladviceofftopic | Useful process confusion, but avoid legal-advice products |
| r/HomeImprovement | Many problems are not software-buying problems |

## Theme Keyword Pool

- Pain words: `pain`, `hate`, `frustrated`, `annoying`, `nightmare`, `struggle`
- Workflow words: `workflow`, `manual`, `spreadsheet`, `copy paste`, `tracking`, `reporting`
- Buyer words: `paid`, `pay for`, `subscription`, `budget`, `too expensive`, `worth it`
- Alternative words: `alternative`, `bloated`, `overkill`, `bad UX`, `doesn't work`
- Operational nouns: `client`, `reminder`, `approval`, `intake`, `follow up`, `invoice`, `dashboard`

## Exclusion Rules

Exclude or heavily down-rank content when it is primarily:

- memes, jokes, giveaways, or self-promotion
- hiring, job application, or resume content
- homework and classroom assignments
- pure entertainment or culture-war discussion
- legal, medical, financial, or mental-health advice requiring a professional conclusion
- posts with no concrete workflow, failed alternative, repeated pain, or next action

## First Collection Plan

Use the high-priority list first. For each subreddit, collect:

- 10 recent posts matching workflow/pain terms
- 10 top posts from the last year matching alternative/tool terms
- 5 comment threads where users describe current workarounds

The first batch should produce 80-120 candidate records before scoring. Human review should focus on the top 20-30 scored signals.

