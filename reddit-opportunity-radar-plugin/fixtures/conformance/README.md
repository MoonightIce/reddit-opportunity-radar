# Host-independent conformance fixtures

These fixtures exercise only the local Adapter seam. They do not represent the
Workbench `/tool-jobs` request body, JobStore receipt, binding resolution, result
acceptance ordering, or declarative view schema. Those host seams remain blocked by
the v1.4 implementation contract. In particular, the fixtures do not define the
host-owned rules for stage-materialized input plus OS sandbox/file-proxy isolation,
initially empty output staging and Result Gate publication, controlled
decisions/observations API with actor ledger and non-replayable DecisionReceipt,
Job-scoped artifact readback integrity, or waiting -> restart -> continue recovery.
Manifest permission validator drift, including the current `secretRefs: []`
disagreement, is also kept explicitly blocked rather than encoded in a local
compatibility shape.
