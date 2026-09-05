import fs from "node:fs";
import path from "node:path";

import { AdapterError } from "./errors.mjs";

const BATCH_ID = /^[a-z0-9][a-z0-9._-]{0,63}$/u;
const STAGE_DIRS = ["collection", "run", "review", "validation", "acceptance"];

function assertRealDirectory(target, code, message) {
  let stat;
  try {
    stat = fs.lstatSync(target);
  } catch {
    throw new AdapterError(code, message);
  }
  if (!stat.isDirectory() || stat.isSymbolicLink()) {
    throw new AdapterError(code, message);
  }
  return fs.realpathSync(target);
}

function listStageFiles(batchDir) {
  const stages = {};
  for (const stage of STAGE_DIRS) {
    const stageDir = path.join(batchDir, stage);
    let entries;
    try {
      entries = fs.readdirSync(stageDir, { withFileTypes: true });
    } catch {
      continue;
    }
    stages[stage] = entries.filter((entry) => entry.isFile()).map((entry) => entry.name).sort();
  }
  return stages;
}

// inspect-history is read-only: no subprocess, no Python, no artifacts to
// publish. It only reads the materialized read-only projection the host
// already built (request.inputBindings.history) and reports what is there --
// the batch list with no batchId, or one batch's per-stage file listing with
// one. Every path derives from a regex-validated batchId or a fixed
// stage-directory name (STAGE_DIRS), never a caller-supplied path segment,
// so there is nothing for a symlink/containment check to catch that the
// regex/allowlist doesn't already rule out.
export async function runInspectHistory(request) {
  const inputRoot = request.inputBindings?.history;
  if (typeof inputRoot !== "string" || inputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' inputBindings entry is required for inspect-history");
  }
  const historyRoot = assertRealDirectory(inputRoot, "RADAR_BINDING_INVALID", "history binding is unavailable");
  const batchesRoot = path.join(historyRoot, "batches");
  const batchId = request.input?.batchId;

  if (batchId === undefined) {
    let entries = [];
    try {
      entries = fs.readdirSync(batchesRoot, { withFileTypes: true });
    } catch {
      // No batches materialized into this projection yet -- an empty list
      // is the honest answer, not an error.
    }
    const batches = entries
      .filter((entry) => entry.isDirectory() && BATCH_ID.test(entry.name))
      .map((entry) => ({ batchId: entry.name, stages: Object.keys(listStageFiles(path.join(batchesRoot, entry.name))) }))
      .sort((left, right) => left.batchId.localeCompare(right.batchId));
    // domainReceipt is the only place for domain-specific data: protocol.mjs's
    // canonicalResult() drops every result field except
    // {outcome,waitingFor,nextStage,domainReceipt,artifacts} before hashing
    // it for the host's resultDigest cross-check, so a top-level `batches`
    // field here would silently vanish rather than reach the caller.
    return { result: { outcome: "succeeded", domainReceipt: { batches } }, artifacts: [] };
  }

  if (typeof batchId !== "string" || !BATCH_ID.test(batchId)) {
    throw new AdapterError("RADAR_BATCH_ID_INVALID", "batchId must match [a-z0-9][a-z0-9._-]{0,63}");
  }
  const batchDir = path.join(batchesRoot, batchId);
  assertRealDirectory(batchDir, "RADAR_BATCH_NOT_FOUND", `no batch materialized for ${batchId}`);
  return { result: { outcome: "succeeded", domainReceipt: { batch: { batchId, stages: listStageFiles(batchDir) } } }, artifacts: [] };
}
