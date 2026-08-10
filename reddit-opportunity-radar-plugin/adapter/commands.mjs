import path from "node:path";

import { AdapterError } from "./errors.mjs";

const BATCH_ID = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const BINDING_REFERENCE = /^binding:[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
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
  "authority",
];

const INPUT_KEYS = {
  "run-analysis": ["kind", "batchId", "limit", "requireRealData"],
  "validate-review": ["kind", "batchId", "expectedRunDigest", "decisions", "observations"],
  "prepare-validation": ["kind", "batchId", "expectedReviewDigest"],
  "run-acceptance": ["kind", "batchId", "expectedValidationDigest"],
  "inspect-history": ["kind", "batchId"],
};

const CAPABILITY_FOR_COMMAND = {
  "radar.run-analysis": "tool.job.start",
  "radar.validate-review": "tool.job.continue",
  "radar.prepare-validation": "tool.job.continue",
  "radar.run-acceptance": "tool.job.continue",
  "radar.inspect-history": "tool.job.inspect",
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
    if (!Array.isArray(input.decisions) || !Array.isArray(input.observations)) {
      throw new AdapterError("RADAR_REQUEST_INVALID", "review input must be arrays");
    }
  }
  if (input.kind === "prepare-validation") {
    validateDigest(input.expectedReviewDigest, "input.expectedReviewDigest");
  }
  if (input.kind === "run-acceptance") {
    validateDigest(input.expectedValidationDigest, "input.expectedValidationDigest");
  }
  return input;
}

function validateBindings(bindings) {
  if (!isRecord(bindings) || Object.keys(bindings).length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "opaque binding references are required");
  }
  for (const [key, value] of Object.entries(bindings)) {
    if (typeof key !== "string" || typeof value !== "string" || !BINDING_REFERENCE.test(value)) {
      throw new AdapterError("RADAR_BINDING_INVALID", "opaque binding reference is invalid");
    }
  }
  return bindings;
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
  const expectedKind = {
    "radar.run-analysis": "run-analysis",
    "radar.validate-review": "validate-review",
    "radar.prepare-validation": "prepare-validation",
    "radar.run-acceptance": "run-acceptance",
    "radar.inspect-history": "inspect-history",
  }[request.command];
  if (input.kind !== expectedKind) {
    throw new AdapterError("RADAR_COMMAND_FORBIDDEN", "command and input kind do not match");
  }
  validateBindings(request.bindings);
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

export function buildFixedArgv(input, context) {
  validateInput(input);
  const pluginRoot = trustedAbsolutePath(context?.pluginRoot, "pluginRoot");
  const historyRoot = trustedAbsolutePath(context?.historyRoot, "historyRoot");
  const pythonExecutable = trustedAbsolutePath(context?.pythonExecutable, "pythonExecutable");
  if (input.kind === "run-acceptance" || input.kind === "inspect-history") {
    throw new AdapterError(
      "RADAR_PREREQUISITE_FAILED",
      "this command remains blocked until the host and dual-source acceptance contracts are frozen",
    );
  }
  const batchId = input.batchId;
  const batch = batchDirectory(historyRoot, batchId);
  const cwd = path.join(pluginRoot, "tool");
  if (input.kind === "run-analysis") {
    return commandEnvelope(
      pythonExecutable,
      [
        "-m",
        "src.reddit_radar.cli",
        "run-mvp",
        "--input",
        path.join(batch, "collection", "candidates.csv"),
        "--batch-id",
        batchId,
        "--output-dir",
        path.join(batch, "run"),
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
        "-m",
        "src.reddit_radar.cli",
        "review-decisions-validate",
        "--cards",
        path.join(batch, "run", "opportunity_cards.json"),
        "--decisions",
        path.join(batch, "inputs", "review", "decisions.json"),
        "--observations",
        path.join(batch, "inputs", "review", "observations.json"),
        "--output-dir",
        path.join(batch, "review"),
      ],
      cwd,
    );
  }
  if (input.kind === "prepare-validation") {
    return commandEnvelope(
      pythonExecutable,
      [
        "-m",
        "src.reddit_radar.cli",
        "prepare-validation",
        "--cards",
        path.join(batch, "run", "opportunity_cards.json"),
        "--decisions",
        path.join(batch, "review", "review-decisions.json"),
        "--review-summary",
        path.join(batch, "review", "review-summary.json"),
        "--output-dir",
        path.join(batch, "validation"),
      ],
      cwd,
    );
  }
  throw new AdapterError("RADAR_COMMAND_FORBIDDEN", "command is not supported");
}

export { BATCH_ID, CAPABILITY_FOR_COMMAND };
