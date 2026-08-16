import {AdapterError} from "./errors.mjs";
import {validateDomainReceipt} from "./domain-gates.mjs";
import {validateArtifacts} from "./artifacts.mjs";

export function validateStagePublication({stage, batchId, receipt, artifactRoot, stagePrefix, artifacts}) {
  const validatedReceipt = validateDomainReceipt(stage, receipt, {batchId});
  const validatedArtifacts = validateArtifacts(artifactRoot, artifacts);
  if (Array.isArray(validatedReceipt.files)) {
    // The real domain CLI's own receipt.files are bare filenames within its
    // stage output directory (e.g. "clusters.json"); artifact.relativePath
    // is relative to the full materialized outputRoot instead (e.g.
    // "batches/<id>/run/clusters.json", see run-analysis.mjs), so the
    // declared set must be re-prefixed with the same stagePrefix before
    // comparing.
    const declared = new Set(validatedReceipt.files.map((file) => `${stagePrefix}/${file}`));
    if (validatedArtifacts.some((artifact) => !declared.has(artifact.relativePath))) {
      throw new AdapterError("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact is not declared by the domain receipt");
    }
  }
  return {receipt: validatedReceipt, artifacts: validatedArtifacts};
}
