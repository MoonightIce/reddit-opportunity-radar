#!/usr/bin/env node

import {AdapterError, isAdapterError} from "../adapter/errors.mjs";
import {buildProbe, DEFAULT_PACKAGE_ROOT} from "../adapter/doctor.mjs";
import {
  acceptedEvent,
  errorEvent,
  parseSingleRequest,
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

async function main() {
  if (process.argv.length === 3 && process.argv[2] === "--workbench-probe") {
    writeEvent(buildProbe({packageRoot: PACKAGE_ROOT, runtimeProvisioned: false}));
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
    // Binding resolution, RuntimeProvisioner and host Gate ordering are deliberately not
    // implemented here. This local P0 binary must fail closed before it can run Python.
    throw blockedUntilHostContract();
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
