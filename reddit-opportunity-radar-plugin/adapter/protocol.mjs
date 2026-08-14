import crypto from "node:crypto";

import { AdapterError, isAdapterError } from "./errors.mjs";
import { validateProcessRequest } from "./commands.mjs";

function jsonString(value) {
  const encoded = JSON.stringify(value);
  if (encoded === undefined) {
    throw new AdapterError("RADAR_REQUEST_INVALID", "value cannot be encoded as JSON");
  }
  return encoded;
}

function canonicalizeValue(value) {
  if (value === null || typeof value === "string" || typeof value === "boolean") {
    return jsonString(value);
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw new AdapterError("RADAR_REQUEST_INVALID", "non-finite numbers are not supported");
    }
    return jsonString(Object.is(value, -0) ? 0 : value);
  }
  if (Array.isArray(value)) {
    return `[${value.map(canonicalizeValue).join(",")}]`;
  }
  if (value !== null && typeof value === "object") {
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${jsonString(key)}:${canonicalizeValue(value[key])}`)
      .join(",")}}`;
  }
  throw new AdapterError("RADAR_REQUEST_INVALID", "unsupported value in canonical JSON");
}

export function canonicalJson(value) {
  return canonicalizeValue(value);
}

export function resultDigest(value) {
  return crypto.createHash("sha256").update(canonicalJson(value), "utf8").digest("hex");
}

export function parseSingleRequest(text) {
  if (typeof text !== "string") {
    throw new AdapterError("RADAR_REQUEST_INVALID", "request input must be text");
  }
  const lines = text.split(/\r?\n/);
  while (lines.length > 0 && lines.at(-1).trim() === "") {
    lines.pop();
  }
  if (lines.length !== 1 || lines[0].trim() === "") {
    throw new AdapterError("RADAR_REQUEST_INVALID", "exactly one non-empty JSONL request is required");
  }
  let parsed;
  try {
    parsed = JSON.parse(lines[0]);
  } catch {
    throw new AdapterError("RADAR_REQUEST_INVALID", "request is not valid JSON");
  }
  return validateProcessRequest(parsed);
}

function safeText(value) {
  return String(value)
    .replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, "")
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/(?:\/Users|\/home|\/private\/(?:var|tmp)|\/var\/folders|\/tmp)\/[^\s]*/g, "<private-path>")
    .replace(/\b(?:sk[-_]|gh[pousr]_|xox[baprs]-)[A-Za-z0-9_-]{12,}\b/gi, "<secret>")
    .slice(0, 1000);
}

export function eventBase(type, requestId = "invalid", jobId = "invalid") {
  return {
    type,
    requestId,
    jobId,
    at: new Date().toISOString(),
  };
}

export function acceptedEvent(request) {
  return eventBase("accepted", request.requestId, request.jobId);
}

export function errorEvent(error, request = undefined) {
  const adapterError = isAdapterError(error)
    ? error
    : new AdapterError("RADAR_REQUEST_INVALID", "adapter request could not be processed");
  return {
    ...eventBase("error", request?.requestId ?? "invalid", request?.jobId ?? "invalid"),
    code: adapterError.code,
    message: safeText(adapterError.message),
  };
}

export function canceledEvent(request, message = "invocation canceled") {
  return {
    ...eventBase("canceled", request.requestId, request.jobId),
    code: "RADAR_CANCELLED",
    message: safeText(message),
  };
}

export function progressEvent(request, stage, progress, message) {
  return {
    ...eventBase("progress", request.requestId, request.jobId),
    stage,
    progress,
    message: safeText(message),
  };
}

export function logEvent(request, level, message) {
  return {
    ...eventBase("log", request.requestId, request.jobId),
    level,
    message: safeText(message),
  };
}

// Mirrors tool-contract.mjs's validateToolResult (Obsidian repo): the real
// host rejects the whole result event if outcome isn't one of these two
// values, or if a waiting outcome's waitingFor isn't one of these four.
// Checked here too so a malformed domain result fails closed inside the
// adapter with a clear RADAR_* code, instead of shipping a resultDigest for
// a result the host will reject anyway.
const RESULT_OUTCOMES = new Set(["succeeded", "waiting"]);
const WAITING_FOR_VALUES = new Set(["human-review", "confirmation", "input", "external"]);

// The digested object is exactly {outcome, waitingFor, nextStage, artifacts,
// domainReceipt} -- nothing more. This must byte-match the Workbench host's
// own recomputation (runtime-port.mjs's resultDigest(event.result), a bare
// stableDigest with no requestId/jobId/stage and no "sha256:" prefix) or
// every real invocation fails closed with PLUGIN_RESULT_DIGEST_MISMATCH.
// jobId/stage identity is already pinned by the Job-scoped dispatch call
// itself; it does not need to be re-encoded into the digest (see
// generic-cli-adapter.md §2 in the Workbench repo).
export function canonicalResult(result, artifacts = []) {
  if (!RESULT_OUTCOMES.has(result?.outcome)) {
    throw new AdapterError("RADAR_RESULT_INVALID", "result outcome must be succeeded or waiting");
  }
  if (result.outcome === "waiting" && !WAITING_FOR_VALUES.has(result.waitingFor)) {
    throw new AdapterError("RADAR_RESULT_INVALID", "waiting result requires a recognized waitingFor value");
  }
  return {
    outcome: result.outcome,
    waitingFor: result.waitingFor ?? null,
    nextStage: result.nextStage ?? null,
    domainReceipt: result.domainReceipt ?? {},
    artifacts: [...artifacts].sort((left, right) => left.relativePath.localeCompare(right.relativePath)),
  };
}

export function resultEvent(request, result, artifacts = []) {
  const canonical = canonicalResult(result, artifacts);
  return {
    ...eventBase("result", request.requestId, request.jobId),
    result: canonical,
    resultDigest: resultDigest(canonical),
  };
}

export function writeEvent(event, output = process.stdout) {
  output.write(`${JSON.stringify(event)}\n`);
}
