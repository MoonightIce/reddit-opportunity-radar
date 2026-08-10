import {AdapterError} from "./errors.mjs";
import {validateDomainReceipt} from "./domain-gates.mjs";
import {validateArtifacts} from "./artifacts.mjs";

export function validateStagePublication({stage, batchId, receipt, artifactRoot, artifacts}) {
  const validatedReceipt = validateDomainReceipt(stage, receipt, {batchId});
  const validatedArtifacts = validateArtifacts(artifactRoot, artifacts);
  if (Array.isArray(validatedReceipt.files)) {
    const declared = new Set(validatedReceipt.files);
    if (validatedArtifacts.some((artifact) => !declared.has(artifact.relativePath))) {
      throw new AdapterError("RADAR_ARTIFACT_SCHEMA_INVALID", "artifact is not declared by the domain receipt");
    }
  }
  return {receipt: validatedReceipt, artifacts: validatedArtifacts};
}
