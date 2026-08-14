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
export async function runAnalysis(request, { pluginRoot }) {
  const historyRoot = request.bindings?.history;
  if (typeof historyRoot !== "string" || historyRoot.length === 0) {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' binding is required for run-analysis");
  }
  const bindingId = request.bindingRefs?.history;
  if (typeof bindingId !== "string") {
    throw new AdapterError("RADAR_BINDING_INVALID", "a 'history' bindingRefs entry is required for run-analysis");
  }
  const pythonExecutable = resolvePython311();
  const command = buildFixedArgv(request.input, { pluginRoot, historyRoot, pythonExecutable });
  const child = spawnFixedProcess(command);
  const { code, signal } = await waitForExit(child);
  if (code !== 0 || signal) {
    // Real subprocess stderr is intentionally not included here -- it is
    // untrusted domain-CLI output that protocol.mjs's safeText() would
    // otherwise have to redact; omitting it entirely is simpler and just as
    // safe, and the exit code alone is enough to fail the stage closed.
    throw new AdapterError("RADAR_GATE_FAILED", `run-mvp did not complete successfully (exit ${code ?? `signal ${signal}`})`);
  }
  const batchDir = path.join(historyRoot, "batches", request.input.batchId);
  const runDir = path.join(batchDir, "run");
  let receipt;
  try {
    receipt = JSON.parse(fs.readFileSync(path.join(runDir, "manifest.json"), "utf8"));
  } catch {
    throw new AdapterError("RADAR_ARTIFACT_MISSING", "run-mvp completed but its manifest could not be read");
  }
  const declaredFiles = Array.isArray(receipt.files) ? receipt.files : [];
  const artifacts = declaredFiles.map((file) => buildArtifactRef(runDir, file, bindingId));
  const { receipt: validatedReceipt, artifacts: validatedArtifacts } = validateStagePublication({
    stage: "analysis",
    batchId: request.input.batchId,
    receipt,
    artifactRoot: runDir,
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
