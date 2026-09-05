#!/usr/bin/env node

import {AdapterError, isAdapterError} from "../adapter/errors.mjs";
import {buildProbe, DEFAULT_PACKAGE_ROOT} from "../adapter/doctor.mjs";
import {runAnalysis} from "../adapter/run-analysis.mjs";
import {runValidateReview} from "../adapter/run-validate-review.mjs";
import {runPrepareValidation} from "../adapter/run-prepare-validation.mjs";
import {runAcceptance} from "../adapter/run-acceptance.mjs";
import {runInspectHistory} from "../adapter/run-inspect-history.mjs";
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

// run-analysis, validate-review, prepare-validation, run-acceptance, and now
// inspect-history are all wired to real execution. inspect-history is
// invoked through the host's separate short-execution (RunSupervisor) path,
// which historically had no binding-resolution mechanism at all -- fixed
// host-side in run-supervisor.mjs (obsidian-generic-cli-adapter-host-goal),
// which now materializes the same real, read-only 'history' projection for
// this capability that a Job gets for tool.job.start, per manifest.json's
// projectionPolicy.stages["tool.job.inspect"].
//
// Dispatch keys off request.input.kind, not request.command: the real host
// pins request.command/request.capability to their submit()-time values for
// a job's entire lifetime, so a continue-dispatch of the same job always
// resends "radar.run-analysis" even when driving the review/validation/
// acceptance stage -- input.kind is the only field that actually changes
// per invocation (see adapter/commands.mjs's KINDS_FOR_COMMAND).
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
    let outcome;
    if (request.input?.kind === "inspect-history") {
      outcome = await runInspectHistory(request);
    } else if (request.input?.kind === "run-analysis") {
      outcome = await runAnalysis(request, {pluginRoot: PACKAGE_ROOT});
    } else if (request.input?.kind === "validate-review") {
      outcome = await runValidateReview(request, {pluginRoot: PACKAGE_ROOT});
    } else if (request.input?.kind === "prepare-validation") {
      outcome = await runPrepareValidation(request, {pluginRoot: PACKAGE_ROOT});
    } else if (request.input?.kind === "run-acceptance") {
      outcome = await runAcceptance(request, {pluginRoot: PACKAGE_ROOT});
    } else {
      throw blockedUntilHostContract();
    }
    writeEvent(resultEvent(request, outcome.result, outcome.artifacts));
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
