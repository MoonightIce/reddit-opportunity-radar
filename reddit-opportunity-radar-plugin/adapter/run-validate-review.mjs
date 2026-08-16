import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { AdapterError } from "./errors.mjs";
import { buildFixedArgv } from "./commands.mjs";
import { spawnFixedProcess } from "./process-tree.mjs";
import { validateStagePublication } from "./publication.mjs";
import { resolvePython311 } from "./runtime.mjs";

const MIME_BY_EXTENSION = new Map([
  [".json", "application/json"],
  [".csv", "text/csv"],
  [".md", "text/markdown"],
]);

// The review stage's own output files (this stage always publishes exactly
// these three -- review-decisions-validate never declares a receipt.files
// list the way run-mvp's manifest.json does, so this list is this adapter's
// own responsibility, not read from the domain receipt).
const REVIEW_OUTPUT_FILES = ["review-decisions.json", "review-summary.json", "review-summary.md"];

function waitForExit(child) {
  return new Promise((resolve, reject) => {
    child.stdout?.on("data", () => {});
    child.stderr?.on("data", () => {});
    child.once("error", reject);
    child.once("exit", (code, signal) => resolve({ code, signal }));
  });
}

function digestFile(target) {
  return crypto.createHash("sha256").update(fs.readFileSync(target)).digest("hex");
}

function buildArtifactRef(root, relativePath, bindingId) {
  const target = path.join(root, ...relativePath.split("/"));
  const bytes = fs.readFileSync(target);
  const mime = MIME_BY_EXTENSION.get(path.extname(relativePath).toLowerCase());
  if (!mime) {
    throw new AdapterError("RADAR_ARTIFACT_SCHEMA_INVALID", `unsupported artifact file type: ${relativePath}`);
  }
  return {
    artifactId: relativePath,
    bindingId,
    relativePath,
    digest: crypto.createHash("sha256").update(bytes).digest("hex"),
    size: bytes.length,
    mime,
  };
}

// Runs the real `review-decisions-validate` CLI end to end. Human
// decisions/observations content never arrives as JSON in request.input --
// per manifest.json's projectionPolicy.stages.review, it is materialized as
// two real files under request.inputBindings.history (one DecisionReceipt
// each, matching the "one opaque file per receipt" DecisionReceipt
// contract -- see the design doc's §2.5/§5.4 notes in the Obsidian repo).
export async function runValidateReview(request, { pluginRoot }) {
  const inputRoot = request.inputBindings?.history;
  if (typeof inputRoot !== "string" || inputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' inputBindings entry is required for validate-review");
  }
  const outputRoot = request.bindings?.history;
  if (typeof outputRoot !== "string" || outputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' binding is required for validate-review");
  }
  const bindingId = request.bindingRefs?.history;
  if (typeof bindingId !== "string") {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' bindingRefs entry is required for validate-review");
  }

  const batchId = request.input.batchId;
  const cardsPath = path.join(inputRoot, "batches", batchId, "run", "opportunity_cards.json");
  let actualRunDigest;
  try {
    actualRunDigest = digestFile(cardsPath);
  } catch {
    throw new AdapterError("RADAR_ARTIFACT_MISSING", "opportunity_cards.json from the analysis stage is not available");
  }
  // This is the Gate-bypass check the design requires: a reviewer must be
  // looking at the exact cards the analysis stage really published, not a
  // stale or substituted copy. expectedRunDigest is the bare-hex digest a
  // reviewer would have seen in the analysis stage's own artifacts list.
  if (actualRunDigest !== request.input.expectedRunDigest) {
    throw new AdapterError("RADAR_RESULT_DIGEST_MISMATCH", "expectedRunDigest does not match the materialized opportunity_cards.json");
  }

  const pythonExecutable = resolvePython311();
  const command = buildFixedArgv(request.input, { pluginRoot, inputRoot, outputRoot, pythonExecutable });
  const child = spawnFixedProcess(command);
  const { code, signal } = await waitForExit(child);
  if (code !== 0 || signal) {
    throw new AdapterError("RADAR_GATE_FAILED", `review-decisions-validate did not complete successfully (exit ${code ?? `signal ${signal}`})`);
  }

  const reviewDir = path.join(outputRoot, "batches", batchId, "review");
  // relativePath must be relative to the full outputRoot, not reviewDir --
  // see the matching comment in run-analysis.mjs's buildArtifactRef call.
  const stagePrefix = `batches/${batchId}/review`;
  let receipt;
  try {
    receipt = JSON.parse(fs.readFileSync(path.join(reviewDir, "review-summary.json"), "utf8"));
  } catch {
    throw new AdapterError("RADAR_ARTIFACT_MISSING", "review-decisions-validate completed but its summary could not be read");
  }
  const artifacts = REVIEW_OUTPUT_FILES.map((file) => buildArtifactRef(outputRoot, `${stagePrefix}/${file}`, bindingId));
  const { receipt: validatedReceipt, artifacts: validatedArtifacts } = validateStagePublication({
    stage: "review",
    batchId,
    receipt,
    artifactRoot: outputRoot,
    stagePrefix,
    artifacts,
  });
  return {
    result: {
      outcome: "waiting",
      waitingFor: "confirmation",
      nextStage: "validation",
      domainReceipt: validatedReceipt,
    },
    artifacts: validatedArtifacts,
  };
}
