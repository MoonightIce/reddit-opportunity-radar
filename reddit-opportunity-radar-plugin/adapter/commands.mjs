import path from "node:path";

import { AdapterError } from "./errors.mjs";

const BATCH_ID = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
// expectedRunDigest/expectedReviewDigest/expectedValidationDigest reference
// the real Workbench artifact digest a reviewer would see in a prior
// stage's `artifacts` list (history-projection.mjs's normalizeArtifact:
// bare hex, no "sha256:" prefix) -- not a Radar-invented prefixed format.
const DIGEST = /^[0-9a-f]{64}$/;
// The real Workbench host's process-jsonl invoke request carries per-binding
// values as real resolved (sandboxed/materialized) absolute paths -- not an
// opaque "binding:xxx" reference string. The opaque bindingId itself travels
// separately in `bindingRefs`, matching tool-contract.mjs's
// validateToolRequest (Obsidian repo, src/manager/tool-contract.mjs). This
// package was originally built without checking that against the real host,
// so PATH_VALUE replaces the old BINDING_REFERENCE opaque-prefix format.
const PATH_VALUE_MAX_LENGTH = 4096;
const BINDING_ID = /^binding_[a-f0-9]{24,64}$/;
const BINDING_NAME = /^[A-Za-z0-9._-]{1,128}$/;
export const FIXED_COMMAND = Symbol("reddit-opportunity-radar.fixed-command");
const REQUEST_KEYS = [
  "schemaVersion",
  "requestId",
  "pluginId",
  "capability",
  "jobId",
  "command",
  "input",
  "bindings",
  // Every real process-jsonl plugin currently gets requiresMaterializedProjection
  // forced true by the host (runtime-port.mjs), so bindingRefs/inputBindings/
  // projection/sandbox are always present on a real invoke request, not just
  // conditionally for a "materialized-sandbox-v1" opt-in. All four must be
  // accepted (their own internal shape is not validated by the real host's
  // own wire schema either -- see tool-contract.mjs's validateToolRequest,
  // which passes them through unvalidated).
  "bindingRefs",
  "inputBindings",
  "projection",
  "sandbox",
  "authority",
];

const INPUT_KEYS = {
  "run-analysis": ["kind", "batchId", "limit", "requireRealData"],
  // decisions/observations are NOT request.input fields -- real human
  // decision content only ever arrives via DecisionReceipt, materialized as
  // real files under request.inputBindings (see run-validate-review.mjs).
  // Modeling them as JSON arrays here was a wrong assumption never checked
  // against the real host contract; expectedRunDigest is the only input
  // this stage legitimately needs (proof the cards being reviewed are the
  // ones the analysis stage actually published, not a stale/tampered copy).
  "validate-review": ["kind", "batchId", "expectedRunDigest"],
  "prepare-validation": ["kind", "batchId", "expectedReviewDigest"],
  "run-acceptance": ["kind", "batchId", "expectedValidationDigest"],
  "inspect-history": ["kind", "batchId"],
};

// The real host's ToolJobOrchestrator.dispatch() pins request.command and
// request.capability to whatever submit() used for a job's entire lifetime
// -- a continue-dispatch (POST /tool-jobs/:id/commands) can never swap in a
// different command or capability (confirmed against the Obsidian repo's
// tool-job-orchestrator.mjs and workbench-api.mjs). "radar.run-analysis"
// therefore names the whole analysis-through-acceptance job family, not
// just the first stage; input.kind (see KINDS_FOR_COMMAND/validateInput) is
// the real per-invocation stage discriminator. An earlier version of this
// file modeled each stage as its own command, which never validated against
// a real continue-dispatched job -- see docs/workbench-plugin-adapter-design.md.
const CAPABILITY_FOR_COMMAND = {
  "radar.run-analysis": "tool.job.start",
  "radar.inspect-history": "tool.job.inspect",
};

const KINDS_FOR_COMMAND = {
  "radar.run-analysis": new Set(["run-analysis", "validate-review", "prepare-validation", "run-acceptance"]),
  "radar.inspect-history": new Set(["inspect-history"]),
};

function isRecord(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function exactKeys(value, allowed, label) {
  if (!isRecord(value)) {
    throw new AdapterError("RADAR_REQUEST_INVALID", `${label} must be an object`);
  }
  const allowedSet = new Set(allowed);
  const actual = Object.keys(value);
  const unknown = actual.filter((key) => !allowedSet.has(key));
  if (unknown.length > 0) {
    throw new AdapterError("RADAR_REQUEST_INVALID", `${label} contains unknown fields`);
  }
  return value;
}

function requiredString(value, label, pattern = IDENTIFIER) {
  if (typeof value !== "string" || !pattern.test(value)) {
    throw new AdapterError("RADAR_REQUEST_INVALID", `${label} is invalid`);
  }
  return value;
}

function requiredBoolean(value, label) {
  if (typeof value !== "boolean") {
    throw new AdapterError("RADAR_REQUEST_INVALID", `${label} is invalid`);
  }
  return value;
}

function validateDigest(value, label) {
  if (typeof value !== "string" || !DIGEST.test(value)) {
    throw new AdapterError("RADAR_REQUEST_INVALID", `${label} is invalid`);
  }
}

function validateInput(input) {
  if (!isRecord(input) || typeof input.kind !== "string" || !INPUT_KEYS[input.kind]) {
    throw new AdapterError("RADAR_COMMAND_FORBIDDEN", "command kind is not supported");
  }
  exactKeys(input, INPUT_KEYS[input.kind], "input");
  if (input.kind !== "inspect-history") {
    requiredString(input.batchId, "input.batchId", BATCH_ID);
  } else if (input.batchId !== undefined) {
    requiredString(input.batchId, "input.batchId", BATCH_ID);
  }

  if (input.kind === "run-analysis") {
    if (input.limit !== undefined && (!Number.isInteger(input.limit) || input.limit < 5 || input.limit > 10)) {
      throw new AdapterError("RADAR_REQUEST_INVALID", "input.limit is outside the allowed range");
    }
    if (input.requireRealData !== true) {
      throw new AdapterError("RADAR_REQUEST_INVALID", "input.requireRealData must be true");
    }
  }
  if (input.kind === "validate-review") {
    validateDigest(input.expectedRunDigest, "input.expectedRunDigest");
  }
  if (input.kind === "prepare-validation") {
    validateDigest(input.expectedReviewDigest, "input.expectedReviewDigest");
  }
  if (input.kind === "run-acceptance") {
    validateDigest(input.expectedValidationDigest, "input.expectedValidationDigest");
  }
  return input;
}

function validatePathMap(value, label, { required = true } = {}) {
  if (value === undefined) {
    if (required) throw new AdapterError("RADAR_BINDING_INVALID", `${label} is required`);
    return value;
  }
  if (!isRecord(value) || (required && Object.keys(value).length === 0)) {
    throw new AdapterError("RADAR_BINDING_INVALID", `${label} must be a non-empty object`);
  }
  for (const [key, path] of Object.entries(value)) {
    if (!BINDING_NAME.test(key) || typeof path !== "string" || path.length === 0 || path.length > PATH_VALUE_MAX_LENGTH || path.includes("\0")) {
      throw new AdapterError("RADAR_BINDING_INVALID", `${label} contains an invalid entry`);
    }
  }
  return value;
}

function validateBindings(bindings) {
  return validatePathMap(bindings, "bindings", { required: true });
}

function validateInputBindings(inputBindings) {
  return validatePathMap(inputBindings, "inputBindings", { required: false });
}

function validateBindingRefs(bindingRefs) {
  if (bindingRefs === undefined) return bindingRefs;
  if (!isRecord(bindingRefs)) {
    throw new AdapterError("RADAR_BINDING_INVALID", "bindingRefs must be an object");
  }
  for (const [key, value] of Object.entries(bindingRefs)) {
    if (!BINDING_NAME.test(key) || typeof value !== "string" || !BINDING_ID.test(value)) {
      throw new AdapterError("RADAR_BINDING_INVALID", "bindingRefs contains an invalid entry");
    }
  }
  return bindingRefs;
}

// projection/sandbox are host-internal materialized-projection bookkeeping
// (see stage-projection.mjs / tool-job-orchestrator.mjs in the Obsidian
// repo). The real host's own wire schema does not validate their internal
// shape either -- only that, when present, they are plain objects -- since
// this package does not currently consume them directly (run-analysis reads
// its input/output directories from `bindings`/`inputBindings` by name).
function validatePlainObject(value, label) {
  if (value === undefined) return value;
  if (!isRecord(value)) {
    throw new AdapterError("RADAR_REQUEST_INVALID", `${label} must be an object`);
  }
  return value;
}

export function validateProcessRequest(request) {
  exactKeys(request, REQUEST_KEYS, "request");
  if (request.schemaVersion !== "workbench.process-request/v1") {
    throw new AdapterError("RADAR_REQUEST_INVALID", "request schema version is unsupported");
  }
  requiredString(request.requestId, "requestId");
  if (request.pluginId !== "reddit-opportunity-radar") {
    throw new AdapterError("RADAR_REQUEST_INVALID", "plugin ID is unsupported");
  }
  requiredString(request.jobId, "jobId");
  if (typeof request.command !== "string" || !CAPABILITY_FOR_COMMAND[request.command]) {
    throw new AdapterError("RADAR_COMMAND_FORBIDDEN", "command is not supported");
  }
  if (request.capability !== CAPABILITY_FOR_COMMAND[request.command]) {
    throw new AdapterError("RADAR_COMMAND_FORBIDDEN", "capability does not permit command");
  }
  const input = validateInput(request.input);
  if (!KINDS_FOR_COMMAND[request.command]?.has(input.kind)) {
    throw new AdapterError("RADAR_COMMAND_FORBIDDEN", "command does not permit this input kind");
  }
  validateBindings(request.bindings);
  validateInputBindings(request.inputBindings);
  validateBindingRefs(request.bindingRefs);
  validatePlainObject(request.projection, "projection");
  validatePlainObject(request.sandbox, "sandbox");
  exactKeys(request.authority, ["confirmed"], "authority");
  if (request.authority.confirmed !== true) {
    throw new AdapterError("RADAR_AUTHORITY_REQUIRED", "explicit authority confirmation is required");
  }
  return request;
}

function trustedAbsolutePath(value, label) {
  if (
    typeof value !== "string" ||
    !path.isAbsolute(value) ||
    value.includes("\0") ||
    value.split(/[\\/]+/).includes("..")
  ) {
    throw new AdapterError("RADAR_PATH_FORBIDDEN", `${label} is not a trusted absolute path`);
  }
  return path.resolve(value);
}

function batchDirectory(historyRoot, batchId) {
  return path.join(historyRoot, "batches", batchId);
}

function commandEnvelope(executable, argv, cwd) {
  return {
    executable,
    argv,
    cwd,
    shell: false,
    env: {
      inherit: false,
      allow: ["PATH", "LANG", "LC_ALL", "PYTHONUNBUFFERED"],
    },
    [FIXED_COMMAND]: true,
  };
}

// inputRoot/outputRoot are deliberately separate roots, not one shared
// historyRoot: the real Workbench host's materialized-projection contract
// (stage-projection.mjs, always active for process-jsonl plugins) hands the
// adapter two DIFFERENT directories per invocation -- inputRoot is a
// read-only copy of only the files the manifest's projectionPolicy declares
// for this stage, outputRoot is a fresh empty tree for this invocation's new
// output. Passing a single directory for both (as an earlier version of
// this file did) works only when the adapter is driven directly and bypasses
// the host's own projection step -- it silently reads/writes the wrong
// directory when driven through a real orchestrated job.
export function buildFixedArgv(input, context) {
  validateInput(input);
  const pluginRoot = trustedAbsolutePath(context?.pluginRoot, "pluginRoot");
  const inputRoot = trustedAbsolutePath(context?.inputRoot, "inputRoot");
  const outputRoot = trustedAbsolutePath(context?.outputRoot, "outputRoot");
  const pythonExecutable = trustedAbsolutePath(context?.pythonExecutable, "pythonExecutable");
  if (input.kind === "inspect-history") {
    // inspect-history is invoked through the host's separate short-execution
    // (RunSupervisor) path, not tool-jobs -- that path has no
    // binding-resolution mechanism at all today (confirmed against
    // workbench-manager.mjs/capability-router.mjs/sandboxed-process-runner.mjs
    // in the Obsidian repo: a bare {intent} request resolves to an empty
    // scratch workspace, zero access to any real history data). Real host
    // work, not yet started.
    throw new AdapterError(
      "RADAR_PREREQUISITE_FAILED",
      "this command remains blocked until the host supports binding resolution for short executions",
    );
  }
  const batchId = input.batchId;
  const inputBatch = batchDirectory(inputRoot, batchId);
  const outputBatch = batchDirectory(outputRoot, batchId);
  const cwd = path.join(pluginRoot, "tool");
  if (input.kind === "run-analysis") {
    return commandEnvelope(
      pythonExecutable,
      [
        // -B: never write __pycache__/*.pyc into the vendored tool/
        // snapshot. This package's own package-digest walk already
        // excludes __pycache__, but nothing else should be able to leave
        // build artifacts inside a plugin package tree either.
        "-B",
        "-m",
        "src.reddit_radar.cli",
        "run-mvp",
        "--input",
        path.join(inputBatch, "collection", "candidates.csv"),
        "--batch-id",
        batchId,
        "--output-dir",
        path.join(outputBatch, "run"),
        "--limit",
        String(input.limit ?? 10),
        "--require-real-data",
        "--minimum-count",
        "80",
        "--maximum-count",
        "120",
        "--rules",
        path.join(pluginRoot, "tool", "config", "signals.json"),
        "--cluster-rules",
        path.join(pluginRoot, "tool", "config", "cluster_rules.json"),
        "--sources",
        path.join(pluginRoot, "tool", "config", "sources.json"),
        "--adapter",
        "manual",
      ],
      cwd,
    );
  }
  if (input.kind === "validate-review") {
    return commandEnvelope(
      pythonExecutable,
      [
        "-B",
        "-m",
        "src.reddit_radar.cli",
        "review-decisions-validate",
        "--cards",
        path.join(inputBatch, "run", "opportunity_cards.json"),
        "--decisions",
        path.join(inputBatch, "inputs", "review", "decisions.json"),
        "--observations",
        path.join(inputBatch, "inputs", "review", "observations.json"),
        "--output-dir",
        path.join(outputBatch, "review"),
      ],
      cwd,
    );
  }
  if (input.kind === "prepare-validation") {
    return commandEnvelope(
      pythonExecutable,
      [
        "-B",
        "-m",
        "src.reddit_radar.cli",
        "prepare-validation",
        "--cards",
        path.join(inputBatch, "run", "opportunity_cards.json"),
        "--decisions",
        path.join(inputBatch, "review", "review-decisions.json"),
        "--review-summary",
        path.join(inputBatch, "review", "review-summary.json"),
        "--output-dir",
        path.join(outputBatch, "validation"),
      ],
      cwd,
    );
  }
  if (input.kind === "run-acceptance") {
    return commandEnvelope(
      pythonExecutable,
      [
        "-B",
        "-m",
        "src.reddit_radar.cli",
        "mvp-accept",
        "--collection-dir",
        path.join(inputBatch, "collection"),
        "--run-dir",
        path.join(inputBatch, "run"),
        "--review-dir",
        path.join(inputBatch, "review"),
        "--validation-dir",
        path.join(inputBatch, "validation"),
        // code_root is the vendored package snapshot itself (same cwd every
        // other stage already runs in) -- it is where the real installed
        // tests/ and src/reddit_radar/ live, not a git checkout.
        "--code-root",
        cwd,
        "--output",
        path.join(outputBatch, "acceptance", "mvp-acceptance.json"),
      ],
      cwd,
    );
  }
  throw new AdapterError("RADAR_COMMAND_FORBIDDEN", "command is not supported");
}

export { BATCH_ID, CAPABILITY_FOR_COMMAND };
