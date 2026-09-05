# Reddit Opportunity Radar Workbench Adapter

This directory is the host-independent P0 package slice for the `workbench.plugin/v1`
and `workbench.process-jsonl/v1` contracts.

It currently provides:

- a network-free manifest and fixed Python 3.11 runtime policy;
- a read-only probe that reports `degraded` until Workbench provisions the managed
  runtime;
- strict one-request JSONL parsing, typed command validation, fixed `argv`,
  `shell=false`, environment allowlisting, safe errors, result digests, and local
  artifact checks;
- negative fixtures for arbitrary paths, unknown fields, digest mismatch, symlinks,
  and protocol framing.

The process schemas in this directory are local adapter drafts. Binding values are
opaque references and the result draft is intentionally not a Workbench JobStore
acceptance schema.

The package intentionally does not claim Workbench integration. The following seams
remain blocked until the host contract is frozen and regression-tested:

- `/tool-jobs` binding resolution and capability/policy dispatch, including a
  stage-materialized read-only input projection and a real OS sandbox, controlled
  file-descriptor boundary, or file proxy; a path string alone must not let the
  Adapter reach a parent root or another absolute path;
- result acceptance ordering before JobStore state transitions;
- persistent JobStore, writer lease, and single `waiting` semantics; each invocation
  must use an initially empty output staging and publish it only after Result Gate;
- immutable `StageOutputReceipt` plus a workbench-controlled decisions/observations
  API, actor ledger, and non-replayable `DecisionReceipt`; direct same-path writes
  are not authorization;
- Job-scoped artifact readback using `(jobId, artifactId)` and the original
  binding/path/size/digest receipt, including cross-Job collision rejection;
- managed runtime provisioning and real history bindings;
- declarative views, ArtifactGateway integration, and Pi evidence selection;
- Radar dual-source `mvp-accept` for an install receipt plus independent history
  receipt.

The local fixtures deliberately do not invent the blocked host execution, staging, or
decision shapes. In particular, they cannot prove materialized-input sandbox escape
prevention, output provenance created only by the current invocation, controlled
decision authority/replay rejection, Job-scoped readback integrity, or waiting ->
restart -> continue conformance. The current host manifest-validator disagreement
about `secretRefs: []` also remains blocked; the package does not chase a temporary
manifest shape.

There is no automatic discovery, scheduled task, OAuth automation, page review, user
outreach, interview, or payment experiment in this package.
