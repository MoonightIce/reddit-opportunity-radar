import fs from "node:fs";
import path from "node:path";

import {AdapterError} from "./errors.mjs";

function fail(message) {
  throw new AdapterError("RADAR_ARTIFACT_SCHEMA_INVALID", message);
}

function safeRelativePath(value) {
  return typeof value === "string" && value.length > 0 && !value.startsWith("/") && !value.includes("\\") && !value.includes("\0") && !value.split("/").includes("..");
}

function readJson(root, relativePath) {
  if (!safeRelativePath(relativePath)) {
    fail("manifest reference is not a safe relative path");
  }
  const target = path.join(root, ...relativePath.split("/"));
  let stat;
  try {
    stat = fs.lstatSync(target);
  } catch {
    fail("manifest reference is missing");
  }
  if (!stat.isFile() || stat.isSymbolicLink()) {
    fail("manifest reference must be a regular file");
  }
  try {
    return JSON.parse(fs.readFileSync(target, "utf8"));
  } catch {
    fail("manifest reference is not valid JSON");
  }
}

export function validatePluginManifest(packageRoot) {
  const root = path.resolve(packageRoot);
  const manifest = readJson(root, "manifest.json");
  if (manifest.schemaVersion !== "workbench.plugin/v1" || manifest.id !== "reddit-opportunity-radar") {
    fail("plugin manifest identity is unsupported");
  }
  if (manifest.protocolVersion !== "workbench.process-jsonl/v1" || JSON.stringify(manifest.kinds) !== JSON.stringify(["tool"])) {
    fail("plugin manifest protocol or kind is unsupported");
  }
  if ("views" in manifest) {
    fail("declarative views are blocked until the host schema is frozen");
  }
  // tool.job.start and tool.job.continue were merged into one capability:
  // the real host's ToolJobOrchestrator.dispatch() pins request.command and
  // request.capability to whatever submit() used for a job's entire
  // lifetime -- a continue-dispatch's body can never swap in a different
  // command or capability. A second "tool.job.continue" capability
  // declaring different commands would therefore never actually be used;
  // request.input.kind is the real per-invocation stage discriminator
  // instead (see commands.mjs's KINDS_FOR_COMMAND).
  if (!Array.isArray(manifest.capabilities) || manifest.capabilities.length !== 2) {
    fail("plugin capabilities are incomplete");
  }
  for (const capability of manifest.capabilities) {
    if (typeof capability.name !== "string" || !Array.isArray(capability.commands)) {
      fail("plugin capability is malformed");
    }
    for (const field of ["inputSchema", "resultSchema"]) {
      if (capability[field] !== undefined) {
        readJson(root, capability[field]);
      }
    }
  }
  if (manifest.runtime?.adapter !== "process-jsonl" || manifest.runtime?.executable !== "./bin/radar-adapter.mjs" || JSON.stringify(manifest.runtime?.probeArgs) !== JSON.stringify(["--workbench-probe"])) {
    fail("plugin runtime declaration is unsupported");
  }
  const executable = path.join(root, "bin", "radar-adapter.mjs");
  const executableStat = fs.lstatSync(executable);
  if (!executableStat.isFile() || executableStat.isSymbolicLink()) {
    fail("plugin adapter executable is not a regular file");
  }
  if (JSON.stringify(manifest.permissions?.network) !== "[]" || JSON.stringify(manifest.permissions?.secretRefs) !== "[]") {
    fail("P0 plugin cannot declare network or secret permissions");
  }
  return manifest;
}
