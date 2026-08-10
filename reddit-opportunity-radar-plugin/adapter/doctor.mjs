import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { validatePluginManifest } from "./manifest.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_PACKAGE_ROOT = path.resolve(HERE, "..");

function packageFiles(root) {
  const result = [];
  function visit(directory) {
    for (const entry of fs.readdirSync(directory, {withFileTypes: true}).sort((a, b) => a.name.localeCompare(b.name))) {
      if (
        entry.name === ".git" ||
        entry.name === "node_modules" ||
        entry.name === "__pycache__" ||
        entry.name === ".venv" ||
        entry.name === "dist" ||
        entry.name === "build" ||
        entry.name.startsWith(".")
      ) {
        continue;
      }
      const current = path.join(directory, entry.name);
      if (entry.isDirectory()) {
        visit(current);
      } else if (entry.isFile()) {
        result.push(current);
      }
    }
  }
  visit(root);
  return result;
}

export function packageDigest(packageRoot = DEFAULT_PACKAGE_ROOT) {
  const root = path.resolve(packageRoot);
  const hash = crypto.createHash("sha256");
  for (const file of packageFiles(root)) {
    const relative = path.relative(root, file).split(path.sep).join("/");
    hash.update(relative, "utf8");
    hash.update("\0", "utf8");
    hash.update(fs.readFileSync(file));
    hash.update("\0", "utf8");
  }
  return `sha256:${hash.digest("hex")}`;
}

export function buildProbe({packageRoot = DEFAULT_PACKAGE_ROOT, runtimeProvisioned = false} = {}) {
  validatePluginManifest(packageRoot);
  const base = {
    adapterVersion: "1.0.0",
    toolVersion: "0.1.0",
    protocolVersion: "workbench.process-jsonl/v1",
    runtime: {
      kind: "managed-python-venv",
      python: ">=3.11,<3.12",
      provisioned: runtimeProvisioned === true,
    },
    capabilities: ["tool.job.start", "tool.job.continue", "tool.job.inspect"],
    packageDigest: packageDigest(packageRoot),
  };
  if (!runtimeProvisioned) {
    return {
      status: "degraded",
      code: "RADAR_RUNTIME_PROVISION_REQUIRED",
      ...base,
    };
  }
  return {status: "ready", ...base};
}

export { DEFAULT_PACKAGE_ROOT };
