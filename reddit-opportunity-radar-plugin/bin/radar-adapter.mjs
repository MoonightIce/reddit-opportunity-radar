#!/usr/bin/env node

import {AdapterError, isAdapterError} from "../adapter/errors.mjs";
import {buildProbe, DEFAULT_PACKAGE_ROOT} from "../adapter/doctor.mjs";
import {runAnalysis} from "../adapter/run-analysis.mjs";
import {resolvePython311} from "../adapter/runtime.mjs";
import {
  acceptedEvent,
  errorEvent,
  parseSingleRequest,
  resultEvent,
  writeEvent,
} from "../adapter/protocol.mjs";

const PACKAGE_ROOT = DEFAULT_PACKAGE_ROOT;

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(Buffer.from(chunk));
  }
  return Buffer.concat(chunks).toString("utf8");
}

function blockedUntilHostContract() {
  return new AdapterError(
    "RADAR_RUNTIME_UNAVAILABLE",
    "managed Python runtime is not provisioned for this invocation",
  );
}

// Only run-analysis is wired to real execution in this first implementation
// slice. review-decisions-validate / prepare-validation / run-acceptance /
// inspect-history stay exactly as blocked as before -- this is a
// deliberately narrow slice, not a general dispatcher, per the design doc's
// own "implementation should not start as one undifferentiated effort".
async function runtimeProvisionedForProbe() {
  try {
    resolvePython311();
    return true;
  } catch {
    return false;
  }
}

async function main() {
  if (process.argv.length === 3 && process.argv[2] === "--workbench-probe") {
    writeEvent(buildProbe({packageRoot: PACKAGE_ROOT, runtimeProvisioned: await runtimeProvisionedForProbe()}));
    return 0;
  }
  if (process.argv.length !== 2) {
    writeEvent(errorEvent(new AdapterError("RADAR_REQUEST_INVALID", "adapter accepts only one JSONL request")));
    return 0;
  }

  const raw = await readStdin();
  let request;
  try {
    request = parseSingleRequest(raw);
    writeEvent(acceptedEvent(request));
    if (request.command === "radar.run-acceptance" || request.command === "radar.inspect-history") {
      throw new AdapterError(
        "RADAR_PREREQUISITE_FAILED",
        "this command remains blocked until host contracts are frozen",
      );
    }
    if (request.command !== "radar.run-analysis") {
      // validate-review / prepare-validation are not wired to real
      // execution in this first slice -- exactly as blocked as before.
      throw blockedUntilHostContract();
    }
    const {result, artifacts} = await runAnalysis(request, {pluginRoot: PACKAGE_ROOT});
    writeEvent(resultEvent(request, result, artifacts));
    return 0;
  } catch (error) {
    writeEvent(errorEvent(error, request));
    return 0;
  }
}

try {
  process.exitCode = await main();
} catch (error) {
  writeEvent(errorEvent(isAdapterError(error) ? error : new AdapterError("RADAR_REQUEST_INVALID", "adapter failed safely")));
  process.exitCode = 0;
}
