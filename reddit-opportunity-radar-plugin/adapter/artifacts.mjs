import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { AdapterError } from "./errors.mjs";

const MAX_ARTIFACT_BYTES = 2_000_000;
const ALLOWED_MIME = new Map([
  [".json", "application/json"],
  [".csv", "text/csv"],
  [".md", "text/markdown"],
]);
const SECRET_PATTERNS = [
  /\bsk-[A-Za-z0-9_-]{20,}\b/i,
  /\bgh[pousr]_[A-Za-z0-9]{20,}\b/i,
  /\bxox[baprs]-[A-Za-z0-9-]{20,}\b/i,
];
const PRIVATE_PATH = /\/(?:Users|home)\/[A-Za-z0-9._-]+/;

function reject(code, message) {
  throw new AdapterError(code, message);
}

function validateRelativePath(relativePath) {
  if (
    typeof relativePath !== "string" ||
    relativePath.length === 0 ||
    relativePath.includes("\0") ||
    relativePath.includes("\\") ||
    path.posix.isAbsolute(relativePath) ||
    relativePath.split("/").some((part) => part === ".." || part === "")
  ) {
    reject("RADAR_PATH_FORBIDDEN", "artifact path is not a safe relative path");
  }
}

// Matches the real Workbench host's artifact ref shape (Obsidian repo,
// history-projection.mjs's normalizeArtifact / artifact-gateway.mjs):
// {artifactId, bindingId, relativePath, digest (bare hex, no "sha256:"
// prefix), size, format, mime}. This package originally invented its own
// {relativePath, sha256, size, mime, schemaVersion} shape without checking
// against the real host -- artifactId/bindingId were missing entirely and
// digest used the wrong field name/prefix, which would have made every real
// artifact ref fail host-side validation.
const ARTIFACT_ID = /^[A-Za-z0-9._:@/-]{1,240}$/;
const BINDING_ID = /^binding_[a-f0-9]{24,64}$/;
const DIGEST_HEX = /^[0-9a-f]{64}$/;

function validateRefShape(ref) {
  if (ref === null || typeof ref !== "object" || Array.isArray(ref)) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact reference must be an object");
  }
  for (const key of ["artifactId", "bindingId", "relativePath", "digest", "size", "mime"]) {
    if (!(key in ref)) {
      reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact reference is incomplete");
    }
  }
  if (typeof ref.artifactId !== "string" || !ARTIFACT_ID.test(ref.artifactId)) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifactId is invalid");
  }
  if (typeof ref.bindingId !== "string" || !BINDING_ID.test(ref.bindingId)) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "bindingId is invalid");
  }
  validateRelativePath(ref.relativePath);
  if (typeof ref.digest !== "string" || !DIGEST_HEX.test(ref.digest)) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact digest is invalid");
  }
  if (!Number.isInteger(ref.size) || ref.size < 0 || ref.size > MAX_ARTIFACT_BYTES) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact size is invalid");
  }
  if (typeof ref.mime !== "string") {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact metadata is invalid");
  }
  const expectedMime = ALLOWED_MIME.get(path.extname(ref.relativePath).toLowerCase());
  if (expectedMime !== ref.mime) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact MIME does not match its file type");
  }
}

function assertNoSymlinkComponents(root, relativePath) {
  let current = root;
  for (const part of relativePath.split("/")) {
    current = path.join(current, part);
    let stat;
    try {
      stat = fs.lstatSync(current);
    } catch {
      reject("RADAR_ARTIFACT_MISSING", "declared artifact is missing");
    }
    if (stat.isSymbolicLink()) {
      reject("RADAR_PATH_FORBIDDEN", "symlink artifacts are not accepted");
    }
  }
}

function assertContained(root, target) {
  const resolvedRoot = fs.realpathSync(root);
  const resolvedTarget = fs.realpathSync(target);
  if (resolvedTarget !== resolvedRoot && !resolvedTarget.startsWith(`${resolvedRoot}${path.sep}`)) {
    reject("RADAR_PATH_FORBIDDEN", "artifact escapes its binding");
  }
}

function scanContent(buffer) {
  const text = buffer.toString("utf8");
  if (SECRET_PATTERNS.some((pattern) => pattern.test(text))) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact contains a secret-like value");
  }
  if (PRIVATE_PATH.test(text)) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact contains a private path");
  }
  return text;
}

export function validateArtifacts(root, artifactRefs) {
  if (!Array.isArray(artifactRefs)) {
    reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifacts must be an array");
  }
  let resolvedRoot;
  let rootStat;
  try {
    rootStat = fs.lstatSync(root);
  } catch {
    reject("RADAR_BINDING_INVALID", "artifact root is unavailable");
  }
  if (!rootStat.isDirectory() || rootStat.isSymbolicLink()) {
    reject("RADAR_PATH_FORBIDDEN", "artifact root is not a regular directory");
  }
  try {
    resolvedRoot = fs.realpathSync(root);
  } catch {
    reject("RADAR_BINDING_INVALID", "artifact root is unavailable");
  }
  const seen = new Set();
  const normalized = [];
  for (const ref of artifactRefs) {
    validateRefShape(ref);
    if (seen.has(ref.relativePath)) {
      reject("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact paths must be unique");
    }
    seen.add(ref.relativePath);
    assertNoSymlinkComponents(resolvedRoot, ref.relativePath);
    const target = path.join(resolvedRoot, ...ref.relativePath.split("/"));
    try {
      assertContained(resolvedRoot, target);
      const stat = fs.lstatSync(target);
      if (!stat.isFile() || stat.isSymbolicLink()) {
        reject("RADAR_PATH_FORBIDDEN", "artifact is not a regular file");
      }
      if (stat.size !== ref.size) {
        reject("RADAR_RESULT_DIGEST_MISMATCH", "artifact size does not match its receipt");
      }
      const bytes = fs.readFileSync(target);
      scanContent(bytes);
      const actual = crypto.createHash("sha256").update(bytes).digest("hex");
      if (actual !== ref.digest) {
        reject("RADAR_RESULT_DIGEST_MISMATCH", "artifact digest does not match its receipt");
      }
      if (ref.mime === "application/json") {
        try {
          JSON.parse(bytes.toString("utf8"));
        } catch {
          reject("RADAR_ARTIFACT_SCHEMA_INVALID", "JSON artifact is not valid JSON");
        }
      }
      normalized.push({...ref});
    } catch (error) {
      if (error instanceof AdapterError) {
        throw error;
      }
      reject("RADAR_ARTIFACT_MISSING", "declared artifact is unavailable");
    }
  }
  return normalized;
}

export { MAX_ARTIFACT_BYTES };
