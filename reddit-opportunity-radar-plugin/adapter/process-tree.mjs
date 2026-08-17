import crypto from "node:crypto";
import {spawn} from "node:child_process";

import {FIXED_COMMAND} from "./commands.mjs";
import {AdapterError} from "./errors.mjs";

// TMPDIR: the host's own sandboxed-process-runner.mjs sets this to a real,
// sandbox-writable scratch directory before ever spawning this adapter's top
// -level process. Without forwarding it here, every descendant (including
// mvp-accept's own nested `python3.11 -m unittest discover`, and any test
// file that calls tempfile.TemporaryDirectory() with no explicit dir=) falls
// back to hardcoded /tmp, /var/tmp, /usr/tmp -- none of which the sandbox
// grants access to -- and fails closed with "No usable temporary directory
// found" instead of using the one directory the sandbox actually allows.
const ENV_ALLOWLIST = ["PATH", "LANG", "LC_ALL", "PYTHONUNBUFFERED", "TMPDIR"];
export const PROCESS_OWNERSHIP = Symbol("reddit-opportunity-radar.process-ownership");

export function allowlistedEnvironment(source = process.env) {
  const environment = {};
  for (const key of ENV_ALLOWLIST) {
    if (typeof source[key] === "string") {
      environment[key] = source[key];
    }
  }
  environment.PYTHONUNBUFFERED = "1";
  // Unlike the per-invocation -B flag (which only covers the one process it
  // is passed to), this env var is inherited by every descendant subprocess
  // by default -- including the ones run-acceptance's mvp-accept spawns
  // internally (a nested `python3.11 -m unittest discover` for its own
  // python Gate, which in turn spawns further subprocess.run([sys.executable,
  // ...]) calls from individual test files that do not each pass -B
  // themselves). Without this, any of those descendants can still leave
  // __pycache__/*.pyc inside the vendored tool/ package snapshot.
  environment.PYTHONDONTWRITEBYTECODE = "1";
  return environment;
}

export function spawnFixedProcess(command, {environment = process.env, spawnImpl = spawn} = {}) {
  if (
    !command ||
    command[FIXED_COMMAND] !== true ||
    command.shell !== false ||
    !Array.isArray(command.argv) ||
    !command.argv.every((value) => typeof value === "string") ||
    typeof command.executable !== "string" ||
    typeof command.cwd !== "string" ||
    !command.executable.startsWith("/") ||
    !command.cwd.startsWith("/")
  ) {
    throw new AdapterError("RADAR_COMMAND_FORBIDDEN", "only fixed shell-free commands may be spawned");
  }
  const child = spawnImpl(command.executable, command.argv, {
    cwd: command.cwd,
    shell: false,
    detached: true,
    env: allowlistedEnvironment(environment),
    stdio: ["ignore", "pipe", "pipe"],
  });
  markProcessOwnership(child);
  return child;
}

export function markProcessOwnership(child, ownerNonce = crypto.randomUUID()) {
  const pid = Number(child?.pid);
  if (!Number.isInteger(pid) || pid <= 0 || typeof ownerNonce !== "string" || ownerNonce.length < 16) {
    throw new AdapterError("RADAR_PROCESS_ORPHANED", "process ownership could not be recorded");
  }
  const ownership = {pid, ownerNonce, spawnedAt: Date.now()};
  Object.defineProperty(child, PROCESS_OWNERSHIP, {value: ownership, configurable: false});
  return ownership;
}

function waitForExit(child, graceMs) {
  if ((child.exitCode !== null && child.exitCode !== undefined) || (child.signalCode !== null && child.signalCode !== undefined)) {
    return Promise.resolve(true);
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        resolve(value);
      }
    };
    const timer = setTimeout(() => finish(false), graceMs);
    child.once("exit", () => finish(true));
    child.once("error", () => finish(true));
  });
}

export async function terminateProcessGroup(child, {graceMs = 500, killProcess = process.kill, ownership} = {}) {
  const pid = Number(child?.pid);
  const recorded = child?.[PROCESS_OWNERSHIP];
  if (
    !Number.isInteger(pid) ||
    pid <= 0 ||
    !recorded ||
    !ownership ||
    ownership.pid !== recorded.pid ||
    ownership.ownerNonce !== recorded.ownerNonce ||
    ownership.spawnedAt !== recorded.spawnedAt
  ) {
    throw new AdapterError("RADAR_PROCESS_ORPHANED", "process ownership could not be verified");
  }
  const firstWait = waitForExit(child, graceMs);
  try {
    killProcess(-pid, "SIGTERM");
  } catch (error) {
    if (error?.code !== "ESRCH") {
      throw new AdapterError("RADAR_PROCESS_ORPHANED", "process group could not be terminated");
    }
  }
  if (await firstWait) {
    return "terminated";
  }
  const secondWait = waitForExit(child, graceMs);
  try {
    killProcess(-pid, "SIGKILL");
  } catch (error) {
    if (error?.code !== "ESRCH") {
      throw new AdapterError("RADAR_PROCESS_ORPHANED", "process group did not terminate safely");
    }
  }
  if (!(await secondWait)) {
    throw new AdapterError("RADAR_PROCESS_ORPHANED", "process group did not terminate safely");
  }
  return "terminated";
}

export {ENV_ALLOWLIST};
