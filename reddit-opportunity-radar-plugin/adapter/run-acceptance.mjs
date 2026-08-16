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

// Runs the real `mvp-accept` CLI end to end -- the final stage. Unlike
// review/validation, it needs no DecisionReceipt; every input is a
// machine-published artifact from a prior accepted stage (manifest.json's
// projectionPolicy.stages.acceptance declares the recurring globs for all
// four: collection/run/review/validation). It is also the only stage that
// ends the job outright (outcome: "succeeded") instead of waiting for a
// further continue-dispatch.
export async function runAcceptance(request, { pluginRoot }) {
  const inputRoot = request.inputBindings?.history;
  if (typeof inputRoot !== "string" || inputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' inputBindings entry is required for run-acceptance");
  }
  const outputRoot = request.bindings?.history;
  if (typeof outputRoot !== "string" || outputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' binding is required for run-acceptance");
  }
  const bindingId = request.bindingRefs?.history;
  if (typeof bindingId !== "string") {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' bindingRefs entry is required for run-acceptance");
  }

  const batchId = request.input.batchId;
  // validation/manifest.json is the validation stage's own definitive
  // decision-outcome artifact (gate_passed/selected_card_ids/pack_count),
  // matching the same "prior stage's headline artifact" convention used by
  // expectedRunDigest (opportunity_cards.json) and expectedReviewDigest
  // (review-summary.json).
  const validationManifestPath = path.join(inputRoot, "batches", batchId, "validation", "manifest.json");
  let actualValidationDigest;
  try {
    actualValidationDigest = digestFile(validationManifestPath);
  } catch {
    throw new AdapterError("RADAR_ARTIFACT_MISSING", "manifest.json from the validation stage is not available");
  }
  if (actualValidationDigest !== request.input.expectedValidationDigest) {
    throw new AdapterError("RADAR_RESULT_DIGEST_MISMATCH", "expectedValidationDigest does not match the materialized validation manifest");
  }

  const pythonExecutable = resolvePython311();
  const command = buildFixedArgv(request.input, { pluginRoot, inputRoot, outputRoot, pythonExecutable });
  const child = spawnFixedProcess(command);
  const { code, signal } = await waitForExit(child);
  if (code !== 0 || signal) {
    throw new AdapterError("RADAR_GATE_FAILED", `mvp-accept did not complete successfully (exit ${code ?? `signal ${signal}`})`);
  }

  const acceptanceDir = path.join(outputRoot, "batches", batchId, "acceptance");
  const stagePrefix = `batches/${batchId}/acceptance`;
  let receipt;
  try {
    receipt = JSON.parse(fs.readFileSync(path.join(acceptanceDir, "mvp-acceptance.json"), "utf8"));
  } catch {
    throw new AdapterError("RADAR_ARTIFACT_MISSING", "mvp-accept completed but its acceptance record could not be read");
  }
  const artifacts = [buildArtifactRef(outputRoot, `${stagePrefix}/mvp-acceptance.json`, bindingId)];
  const { receipt: validatedReceipt, artifacts: validatedArtifacts } = validateStagePublication({
    stage: "acceptance",
    batchId,
    receipt,
    artifactRoot: outputRoot,
    stagePrefix,
    artifacts,
  });
  return {
    result: {
      outcome: "succeeded",
      nextStage: "acceptance",
      domainReceipt: validatedReceipt,
    },
    artifacts: validatedArtifacts,
  };
}
