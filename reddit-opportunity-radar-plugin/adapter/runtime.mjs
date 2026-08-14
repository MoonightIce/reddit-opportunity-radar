import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";

import { AdapterError } from "./errors.mjs";

// This first implementation slice deliberately does not implement the
// managed-python-venv provisioner/RuntimeProvisioner machinery (that is
// explicitly out of scope -- design doc §18 condition 5 / condition 10 --
// until this package has its own packaging metadata). It resolves a real,
// already-installed system Python 3.11 instead, matching this repo's own
// existing convention (acceptance.py hardcodes "python3.11" on PATH; the
// unittest suite uses sys.executable). No path here is specific to one
// developer's machine -- REDDIT_RADAR_PYTHON is the explicit override seam,
// and every other candidate is a real per-OS-package-manager install
// location or a PATH lookup.
const CANDIDATE_PATHS = [
  "/opt/homebrew/bin/python3.11",
  "/usr/local/bin/python3.11",
  path.join(os.homedir(), ".local", "bin", "python3.11"),
];

function isExecutableFile(candidate) {
  if (typeof candidate !== "string" || candidate.length === 0) {
    return false;
  }
  try {
    // Interpreter installs are routinely symlinks (pyenv/uv/Homebrew all do
    // this for a real, versioned binary) -- that's a normal system-install
    // pattern, not adversarial content this plugin controls, unlike
    // artifact files under a binding. Follow the link and check what it
    // actually resolves to.
    const stat = fs.statSync(candidate);
    return stat.isFile();
  } catch {
    return false;
  }
}

function resolveViaPath() {
  try {
    const found = execFileSync("/usr/bin/which", ["python3.11"], { encoding: "utf8" }).trim();
    return found.length > 0 && path.isAbsolute(found) ? found : null;
  } catch {
    return null;
  }
}

function isReal311(candidate) {
  try {
    return /^Python 3\.11\./.test(execFileSync(candidate, ["--version"], { encoding: "utf8" }).trim());
  } catch {
    return false;
  }
}

export function resolvePython311({ env = process.env } = {}) {
  const override = env.REDDIT_RADAR_PYTHON;
  if (typeof override === "string" && override.length > 0) {
    if (!isExecutableFile(override) || !isReal311(override)) {
      throw new AdapterError("RADAR_RUNTIME_UNAVAILABLE", "REDDIT_RADAR_PYTHON does not point at a real Python 3.11 interpreter");
    }
    return override;
  }
  for (const candidate of CANDIDATE_PATHS) {
    if (isExecutableFile(candidate) && isReal311(candidate)) {
      return candidate;
    }
  }
  const viaPath = resolveViaPath();
  if (viaPath && isExecutableFile(viaPath) && isReal311(viaPath)) {
    return viaPath;
  }
  throw new AdapterError("RADAR_RUNTIME_UNAVAILABLE", "no real Python 3.11 interpreter could be found on this host");
}
