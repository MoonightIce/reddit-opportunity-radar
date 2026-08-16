import {AdapterError} from "./errors.mjs";

function fail(code, message) {
  throw new AdapterError(code, message);
}

function record(value, message) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    fail("RADAR_ARTIFACT_SCHEMA_INVALID", message);
  }
  return value;
}

function sameBatch(receipt, batchId) {
  if (receipt.batch_id !== batchId && receipt.batchId !== batchId) {
    fail("RADAR_GATE_FAILED", "domain receipt batch ID does not match the request");
  }
}

function passed(value, message) {
  if (value !== true) {
    fail("RADAR_GATE_FAILED", message);
  }
}

export function validateDomainReceipt(stage, receipt, {batchId} = {}) {
  const value = record(receipt, "domain receipt must be an object");
  if (typeof batchId !== "string" || batchId.length === 0) {
    fail("RADAR_REQUEST_INVALID", "batch ID is required for domain receipt validation");
  }
  if (stage !== "acceptance") {
    sameBatch(value, batchId);
  }
  if (stage === "analysis") {
    passed(value.config?.real_data_acceptance, "analysis real-data Gate did not pass");
    passed(value.output_gate?.passed, "analysis output Gate did not pass");
    if (!Array.isArray(value.files) || value.files.length === 0) {
      fail("RADAR_ARTIFACT_SCHEMA_INVALID", "analysis manifest does not declare artifacts");
    }
    if (!Number.isInteger(value.counts?.card_count) || value.counts.card_count < 5 || value.counts.card_count > 10) {
      fail("RADAR_GATE_FAILED", "analysis card count is outside the accepted range");
    }
  } else if (stage === "review") {
    passed(value.gate_passed, "review Gate did not pass");
    if (value.coverage?.missing?.length || value.coverage?.extra?.length || value.coverage?.duplicate?.length) {
      fail("RADAR_GATE_FAILED", "review coverage is incomplete");
    }
    if (!Number.isInteger(value.coverage?.cards) || value.coverage.cards !== value.coverage.decisions) {
      fail("RADAR_GATE_FAILED", "review decision coverage does not match cards");
    }
    if (!Array.isArray(value.selected_card_ids) || value.selected_card_ids.length < 1 || value.selected_card_ids.length > 3) {
      fail("RADAR_GATE_FAILED", "review selected card count is outside the accepted range");
    }
  } else if (stage === "validation") {
    passed(value.gate_passed, "validation Gate did not pass");
    if (!Number.isInteger(value.pack_count) || value.pack_count < 1 || value.pack_count > 3) {
      fail("RADAR_GATE_FAILED", "validation pack count is outside the accepted range");
    }
    if (!Array.isArray(value.selected_card_ids) || value.selected_card_ids.length !== value.pack_count) {
      fail("RADAR_GATE_FAILED", "validation selected cards do not match pack count");
    }
  } else if (stage === "acceptance") {
    passed(value.passed, "acceptance Gate did not pass");
    // "history" replaces the old "git" gate name: the real adapter never has
    // direct access to a live git working tree for either the installed
    // package or the synced history repo (see acceptance.py's _history_gate
    // docstring) -- it is a secret/private-path content scan across the
    // materialized batch directories instead of a git-status check.
    for (const gate of ["collection", "run", "review", "validation", "python", "history"]) {
      passed(value.gates?.[gate]?.passed, `acceptance ${gate} Gate did not pass`);
    }
  } else {
    fail("RADAR_REQUEST_INVALID", "unsupported receipt stage");
  }
  return value;
}
