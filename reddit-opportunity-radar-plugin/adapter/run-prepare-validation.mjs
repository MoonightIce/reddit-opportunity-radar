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

// Runs the real `prepare-validation` CLI end to end. Unlike validate-review,
// this stage needs no DecisionReceipt: every input (opportunity_cards.json,
// review-decisions.json, review-summary.json) is a machine-published
// artifact from a prior accepted stage, not raw human decision content, so
// the manifest's declared recurring globs alone are enough to materialize
// them (see manifest.json's projectionPolicy.stages.validation).
export async function runPrepareValidation(request, { pluginRoot }) {
  const inputRoot = request.inputBindings?.history;
  if (typeof inputRoot !== "string" || inputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' inputBindings entry is required for prepare-validation");
  }
  const outputRoot = request.bindings?.history;
  if (typeof outputRoot !== "string" || outputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' binding is required for prepare-validation");
  }
  const bindingId = request.bindingRefs?.history;
  if (typeof bindingId !== "string") {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' bindingRefs entry is required for prepare-validation");
  }

  const batchId = request.input.batchId;
  // review-summary.json (not review-decisions.json) is the review stage's
  // definitive decision-outcome artifact (gate_passed/selected_card_ids/
  // coverage) -- matching validate-review's own choice of
  // opportunity_cards.json as "the artifact a reviewer would reference",
  // this is the artifact a validator would reference to confirm they're
  // packaging the review that was really accepted, not a substituted one.
  const summaryPath = path.join(inputRoot, "batches", batchId, "review", "review-summary.json");
  let actualReviewDigest;
  try {
    actualReviewDigest = digestFile(summaryPath);
  } catch {
    throw new AdapterError("RADAR_ARTIFACT_MISSING", "review-summary.json from the review stage is not available");
  }
  if (actualReviewDigest !== request.input.expectedReviewDigest) {
    throw new AdapterError("RADAR_RESULT_DIGEST_MISMATCH", "expectedReviewDigest does not match the materialized review-summary.json");
  }

  const pythonExecutable = resolvePython311();
  const command = buildFixedArgv(request.input, { pluginRoot, inputRoot, outputRoot, pythonExecutable });
  const child = spawnFixedProcess(command);
  const { code, signal } = await waitForExit(child);
  if (code !== 0 || signal) {
    throw new AdapterError("RADAR_GATE_FAILED", `prepare-validation did not complete successfully (exit ${code ?? `signal ${signal}`})`);
  }

  const validationDir = path.join(outputRoot, "batches", batchId, "validation");
  const stagePrefix = `batches/${batchId}/validation`;
  let receipt;
  try {
    receipt = JSON.parse(fs.readFileSync(path.join(validationDir, "manifest.json"), "utf8"));
  } catch {
    throw new AdapterError("RADAR_ARTIFACT_MISSING", "prepare-validation completed but its manifest could not be read");
  }
  const declaredFiles = Array.isArray(receipt.files) ? receipt.files : [];
  const artifacts = declaredFiles.map((file) => buildArtifactRef(outputRoot, `${stagePrefix}/${file}`, bindingId));
  const { receipt: validatedReceipt, artifacts: validatedArtifacts } = validateStagePublication({
    stage: "validation",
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
      nextStage: "acceptance",
      domainReceipt: validatedReceipt,
    },
    artifacts: validatedArtifacts,
  };
}
