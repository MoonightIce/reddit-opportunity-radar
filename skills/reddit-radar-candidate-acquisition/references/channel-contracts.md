# Candidate acquisition channel matrix

This reference is for route selection and manifest interpretation. It does not
replace the Radar CLI schema or reproduce its validation rules.

| Route | Fixed CLI behavior | Safe terminal/waiting evidence | Never do |
| --- | --- | --- | --- |
| `manual-import` | `discover run --plan-dir ... [--manual-input CSV-or-JSON] --output-dir ...` | `waiting_for_manual_input` when a manual-only plan has no usable input; accepted rows otherwise continue to page review | Do not synthesize title/summary/provenance or accept a self-reported review/access state |
| `reddit-oauth-search` | `discover run --plan-dir ... --output-dir ...`; the approved adapter reads its bearer token from the environment | `waiting_for_source_credentials` with missing token; executed query receipts and candidate lineage when authorized | Do not add token argv, call an alternate API, change QuerySpec limits, or store the token |
| `public-web-search-receipt` | `discover run` emits `public-web-search-template.json`; `discover continue --receipt-kind public-web-search ...` imports a bound receipt | `waiting_for_source_receipt` before receipt; after import, usually `waiting_for_page_review` if candidates exist | Do not browse, use snippets, accept an unplanned query, or treat a receipt as page review |

## Routing checklist

Before invoking a command, verify only these user-supplied values:

1. `batch-id`, plan directory, and output directory are explicit and each output
   location is new.
2. The selected channel is one of the three names above and is present/enabled in
   the published plan. For mixed plans, keep all selected channels in one plan so
   the CLI preserves cross-channel `discovery_refs` after canonical URL dedupe.
3. Manual input is a regular CSV/JSON file, not a directory or a path assembled
   from untrusted row data. The CLI owns row typing and batch/provenance checks.
4. OAuth has no token argument. If the token is absent, stop after the waiting
   checkpoint and do not call or simulate the adapter.
5. Public receipt is an external evidence handoff. Its exact query coverage,
   canonical Reddit URLs, limits, provenance, and raw receipt digest are checked by
   `discover continue`; a failure publishes no next directory.

## Stage handoff table

After `discover run` or `discover continue`, inspect the manifest rather than
guessing from the process exit code:

| Manifest signal | Meaning | Next action owned by this Skill |
| --- | --- | --- |
| `waiting_for_manual_input` | A manual obligation remains | Supply a typed manual file and re-run into a new directory, or report that input is unavailable |
| `waiting_for_source_credentials` | OAuth cannot execute | Obtain authorization through the approved credential path; never put it in the receipt/artifact |
| `waiting_for_source_receipt` | Public receipt is required | Produce/obtain the plan-bound receipt outside the CLI, then use the exact `discover continue` command |
| `waiting_for_page_review` | Candidate acquisition is complete for this slice | Stop and hand off to the separate page-review workflow |
| non-zero / no new directory | Technical or contract failure | Preserve the prior stage, report the CLI error, and do not widen scope |

`required_next_steps` may contain multiple obligations. Do not hide a credential,
manual-input, source-receipt, or expansion obligation merely because another route
also produced candidates.
