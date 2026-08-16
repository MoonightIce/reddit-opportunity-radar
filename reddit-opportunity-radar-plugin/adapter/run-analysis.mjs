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
    let stderr = "";
    child.stdout?.on("data", () => {});
    child.stderr?.on("data", (chunk) => {
      stderr += chunk;
    });
    child.once("error", reject);
    child.once("exit", (code, signal) => resolve({ code, signal, stderr }));
  });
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

// Runs the real `run-mvp` (analysis stage) CLI end to end: real subprocess,
// real domain-receipt/artifact-integrity Gate, real waiting-state result.
// review-decisions-validate / prepare-validation / run-acceptance stay
// exactly as blocked as they were before this file existed -- this is a
// deliberately narrow first slice, not a general dispatcher.
//
// request.bindings.history and request.inputBindings.history are TWO
// DIFFERENT directories under the real host's materialized-projection
// contract (stage-projection.mjs) -- inputBindings is a read-only copy of
// only what manifest.json's projectionPolicy declares as this stage's
// inputs (batches/*/collection/**), bindings is a fresh empty tree for this
// invocation's own new output (batches/*/run/**). An earlier version of
// this file read/wrote a single "historyRoot" for both, which only worked
// when the adapter was driven directly (bypassing real materialization) --
// verified empirically to fail (missing candidates.csv) through a real
// orchestrated job, since the real inputBindings/bindings are never the
// same directory.
export async function runAnalysis(request, { pluginRoot }) {
  const inputRoot = request.inputBindings?.history;
  if (typeof inputRoot !== "string" || inputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' inputBindings entry is required for run-analysis");
  }
  const outputRoot = request.bindings?.history;
  if (typeof outputRoot !== "string" || outputRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' binding is required for run-analysis");
  }
  const bindingId = request.bindingRefs?.history;
  if (typeof bindingId !== "string") {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' bindingRefs entry is required for run-analysis");
  }
  const pythonExecutable = resolvePython311();
  const command = buildFixedArgv(request.input, { pluginRoot, inputRoot, outputRoot, pythonExecutable });
  const child = spawnFixedProcess(command);
  const { code, signal } = await waitForExit(child);
  if (code !== 0 || signal) {
    // Real subprocess stderr is intentionally not included here -- it is
    // untrusted domain-CLI output that protocol.mjs's safeText() would
    // otherwise have to redact; omitting it entirely is simpler and just as
    // safe, and the exit code alone is enough to fail the stage closed.
    throw new AdapterError("RADAR_GATE_FAILED", `run-mvp did not complete successfully (exit ${code ?? `signal ${signal}`})`);
  }
  const batchDir = path.join(outputRoot, "batches", request.input.batchId);
  const runDir = path.join(batchDir, "run");
  // Artifact relativePath must be relative to the FULL materialized output
  // root (the same directory the host hands back as request.bindings.history)
  // -- not to this stage's own subdirectory -- because the host's
  // stage-artifact.mjs matches it against the capability's declaredOutputs
  // glob ("batches/*/run/**"), which a bare filename like "clusters.json"
  // can never satisfy. An earlier version of this file used runDir-relative
  // paths, which only "worked" because no real-orchestrator run had ever
  // reached the acceptResult/provenance-check step before.
  const stagePrefix = `batches/${request.input.batchId}/run`;
  let receipt;
  try {
    receipt = JSON.parse(fs.readFileSync(path.join(runDir, "manifest.json"), "utf8"));
  } catch {
    throw new AdapterError("RADAR_ARTIFACT_MISSING", "run-mvp completed but its manifest could not be read");
  }
  const declaredFiles = Array.isArray(receipt.files) ? receipt.files : [];
  const artifacts = declaredFiles.map((file) => buildArtifactRef(outputRoot, `${stagePrefix}/${file}`, bindingId));
  const { receipt: validatedReceipt, artifacts: validatedArtifacts } = validateStagePublication({
    stage: "analysis",
    batchId: request.input.batchId,
    receipt,
    artifactRoot: outputRoot,
    stagePrefix,
    artifacts,
  });
  return {
    result: {
      outcome: "waiting",
      waitingFor: "human-review",
      nextStage: "review",
      domainReceipt: validatedReceipt,
    },
    artifacts: validatedArtifacts,
  };
}
