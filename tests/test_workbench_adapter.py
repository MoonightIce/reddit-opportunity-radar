from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "reddit-opportunity-radar-plugin"
ADAPTER = PLUGIN / "bin" / "radar-adapter.mjs"


def request_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schemaVersion": "workbench.process-request/v1",
        "requestId": "request-001",
        "pluginId": "reddit-opportunity-radar",
        "capability": "tool.job.start",
        "jobId": "job-001",
        "command": "radar.run-analysis",
        "input": {
            "kind": "run-analysis",
            "batchId": "batch-001",
            "limit": 10,
            "requireRealData": True,
        },
        "bindings": {
            "history": "binding:history/default",
            "runtimeCache": "binding:runtime/default",
        },
        "authority": {"confirmed": True},
    }
    payload.update(overrides)
    return payload


def run_adapter(stdin: str = "", *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", str(ADAPTER), *args],
        cwd=ROOT,
        input=stdin,
        text=True,
        capture_output=True,
        check=False,
    )


class WorkbenchAdapterTest(unittest.TestCase):
    def test_probe_is_read_only_and_reports_runtime_degraded_without_provisioning(self) -> None:
        before = sorted(str(path.relative_to(PLUGIN)) for path in PLUGIN.rglob("*") if path.is_file()) if PLUGIN.exists() else []
        completed = run_adapter("", "--workbench-probe")
        after = sorted(str(path.relative_to(PLUGIN)) for path in PLUGIN.rglob("*") if path.is_file()) if PLUGIN.exists() else []

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        self.assertEqual(before, after)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        probe = json.loads(lines[0])
        self.assertEqual(probe["status"], "degraded")
        self.assertEqual(probe["code"], "RADAR_RUNTIME_PROVISION_REQUIRED")
        self.assertEqual(probe["protocolVersion"], "workbench.process-jsonl/v1")

    def test_valid_request_emits_accepted_then_safe_runtime_error(self) -> None:
        completed = run_adapter(json.dumps(request_payload()) + "\n")

        self.assertEqual(completed.returncode, 0, completed.stderr)
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual([event["type"] for event in events], ["accepted", "error"])
        self.assertEqual(events[0]["requestId"], "request-001")
        self.assertEqual(events[1]["code"], "RADAR_RUNTIME_UNAVAILABLE")
        self.assertNotIn("/Users/", events[1]["message"])
        self.assertNotIn("/runtime/", events[1]["message"])

    def test_second_nonempty_line_is_rejected_without_accepted_event(self) -> None:
        stdin = json.dumps(request_payload()) + "\n{" + '"unexpected":true}' + "\n"
        completed = run_adapter(stdin)

        self.assertEqual(completed.returncode, 0, completed.stderr)
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual([event["type"] for event in events], ["error"])
        self.assertEqual(events[0]["code"], "RADAR_REQUEST_INVALID")

    def test_unknown_request_field_and_untrusted_path_are_rejected(self) -> None:
        unknown = request_payload()
        unknown["argv"] = ["rm", "-rf", "/"]
        completed = run_adapter(json.dumps(unknown) + "\n")
        event = json.loads(completed.stdout)
        self.assertEqual(event["code"], "RADAR_REQUEST_INVALID")

        path_input = request_payload(
            bindings={"history": "/tmp/history", "runtimeCache": "binding:runtime/default"}
        )
        completed = run_adapter(json.dumps(path_input) + "\n")
        event = json.loads(completed.stdout)
        self.assertEqual(event["code"], "RADAR_BINDING_INVALID")

    def test_fixed_analysis_argv_is_derived_from_trusted_context(self) -> None:
        script = """
import { buildFixedArgv } from './reddit-opportunity-radar-plugin/adapter/commands.mjs';
const result = buildFixedArgv(
  {kind: 'run-analysis', batchId: 'batch-001', limit: 10, requireRealData: true},
  {pluginRoot: '/plugin', historyRoot: '/history', pythonExecutable: '/runtime/python'}
);
process.stdout.write(JSON.stringify(result));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["shell"], False)
        self.assertEqual(result["cwd"], "/plugin/tool")
        self.assertEqual(
            result["argv"],
            [
                "-m",
                "src.reddit_radar.cli",
                "run-mvp",
                "--input",
                "/history/batches/batch-001/collection/candidates.csv",
                "--batch-id",
                "batch-001",
                "--output-dir",
                "/history/batches/batch-001/run",
                "--limit",
                "10",
                "--require-real-data",
                "--minimum-count",
                "80",
                "--maximum-count",
                "120",
                "--rules",
                "/plugin/tool/config/signals.json",
                "--cluster-rules",
                "/plugin/tool/config/cluster_rules.json",
                "--sources",
                "/plugin/tool/config/sources.json",
                "--adapter",
                "manual",
            ],
        )

    def test_review_and_validation_argv_are_fixed_and_acceptance_stays_blocked(self) -> None:
        script = """
import { buildFixedArgv } from './reddit-opportunity-radar-plugin/adapter/commands.mjs';
const context = {pluginRoot: '/plugin', historyRoot: '/history', pythonExecutable: '/runtime/python'};
const review = buildFixedArgv({kind: 'validate-review', batchId: 'batch-001', expectedRunDigest: 'sha256:' + 'a'.repeat(64), decisions: [], observations: []}, context);
const validation = buildFixedArgv({kind: 'prepare-validation', batchId: 'batch-001', expectedReviewDigest: 'sha256:' + 'b'.repeat(64)}, context);
let blocked;
try { buildFixedArgv({kind: 'run-acceptance', batchId: 'batch-001', expectedValidationDigest: 'sha256:' + 'c'.repeat(64)}, context); }
catch (error) { blocked = error.code; }
process.stdout.write(JSON.stringify({review: review.argv, validation: validation.argv, blocked}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(
            result["review"],
            [
                "-m",
                "src.reddit_radar.cli",
                "review-decisions-validate",
                "--cards",
                "/history/batches/batch-001/run/opportunity_cards.json",
                "--decisions",
                "/history/batches/batch-001/inputs/review/decisions.json",
                "--observations",
                "/history/batches/batch-001/inputs/review/observations.json",
                "--output-dir",
                "/history/batches/batch-001/review",
            ],
        )
        self.assertEqual(
            result["validation"],
            [
                "-m",
                "src.reddit_radar.cli",
                "prepare-validation",
                "--cards",
                "/history/batches/batch-001/run/opportunity_cards.json",
                "--decisions",
                "/history/batches/batch-001/review/review-decisions.json",
                "--review-summary",
                "/history/batches/batch-001/review/review-summary.json",
                "--output-dir",
                "/history/batches/batch-001/validation",
            ],
        )
        self.assertEqual(result["blocked"], "RADAR_PREREQUISITE_FAILED")

    def test_result_digest_matches_independent_known_canonical_json(self) -> None:
        script = """
import { resultDigest } from './reddit-opportunity-radar-plugin/adapter/protocol.mjs';
process.stdout.write(resultDigest({b: 'x', a: 1}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        expected = hashlib.sha256(b'{"a":1,"b":"x"}').hexdigest()
        self.assertEqual(completed.stdout, expected)

    def test_artifact_digest_and_symlink_mismatches_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "manifest.json"
            artifact.write_text('{"schemaVersion":"radar.manifest/v1"}\n', encoding="utf-8")
            digest = f"sha256:{hashlib.sha256(artifact.read_bytes()).hexdigest()}"
            script = f"""
import {{ validateArtifacts }} from './reddit-opportunity-radar-plugin/adapter/artifacts.mjs';
const root = {json.dumps(str(root))};
const good = {{relativePath: 'manifest.json', sha256: {json.dumps(digest)}, size: 38, mime: 'application/json', schemaVersion: 'radar.manifest/v1'}};
for (const item of [good, {{...good, sha256: 'sha256:' + '0'.repeat(64)}}, {{...good, relativePath: '../manifest.json'}}]) {{
  try {{ validateArtifacts(root, [item]); process.stdout.write('ok\\n'); }}
  catch (error) {{ process.stdout.write(error.code + '\\n'); }}
}}
"""
            completed = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout.splitlines(), ["ok", "RADAR_RESULT_DIGEST_MISMATCH", "RADAR_PATH_FORBIDDEN"])

            outside = root / "outside.json"
            outside.write_text(artifact.read_text(encoding="utf-8"), encoding="utf-8")
            link = root / "linked.json"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("symlink is unavailable in this test environment")
            link_script = f"""
import {{ validateArtifacts }} from './reddit-opportunity-radar-plugin/adapter/artifacts.mjs';
try {{ validateArtifacts({json.dumps(str(root))}, [{{relativePath: 'linked.json', sha256: {json.dumps(digest)}, size: 38, mime: 'application/json', schemaVersion: 'radar.manifest/v1'}}]); process.stdout.write('ok'); }}
catch (error) {{ process.stdout.write(error.code); }}
"""
            completed = subprocess.run(
                ["node", "--input-type=module", "-e", link_script],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout, "RADAR_PATH_FORBIDDEN")

    def test_spawn_is_shell_free_and_excludes_secret_environment_values(self) -> None:
        script = """
import { buildFixedArgv } from './reddit-opportunity-radar-plugin/adapter/commands.mjs';
import { spawnFixedProcess } from './reddit-opportunity-radar-plugin/adapter/process-tree.mjs';
let captured;
const command = buildFixedArgv({kind: 'run-analysis', batchId: 'batch-001', limit: 10, requireRealData: true}, {pluginRoot: '/plugin', historyRoot: '/history', pythonExecutable: '/runtime/python'});
spawnFixedProcess(
  command,
  {environment: {PATH: '/safe', REDDIT_BEARER_TOKEN: 'must-not-pass'}, spawnImpl: (...args) => { captured = args; return {pid: 42}; }}
);
process.stdout.write(JSON.stringify({executable: captured[0], argv: captured[1], options: captured[2]}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        captured = json.loads(completed.stdout)
        self.assertEqual(captured["executable"], "/runtime/python")
        self.assertFalse(captured["options"]["shell"])
        self.assertTrue(captured["options"]["detached"])
        self.assertNotIn("REDDIT_BEARER_TOKEN", captured["options"]["env"])
        self.assertEqual(captured["options"]["env"]["PYTHONUNBUFFERED"], "1")

    def test_unbranded_spawn_command_is_rejected(self) -> None:
        script = """
import { spawnFixedProcess } from './reddit-opportunity-radar-plugin/adapter/process-tree.mjs';
try { spawnFixedProcess({executable: '/bin/sh', argv: ['-c', 'echo unsafe'], cwd: '/', shell: false}, {spawnImpl: () => ({pid: 1})}); process.stdout.write('unexpected'); }
catch (error) { process.stdout.write(error.code); }
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "RADAR_COMMAND_FORBIDDEN")

    def test_cancel_terminates_owned_process_group(self) -> None:
        script = """
import { markProcessOwnership, terminateProcessGroup } from './reddit-opportunity-radar-plugin/adapter/process-tree.mjs';
const calls = [];
const handlers = {};
const child = {pid: 42, exitCode: null, signalCode: null, once: (name, fn) => { handlers[name] = fn; }};
const ownership = markProcessOwnership(child, 'owner-nonce-000001');
const result = await terminateProcessGroup(child, {
  graceMs: 10,
  ownership,
  killProcess: (pid, signal) => { calls.push([pid, signal]); if (signal === 'SIGTERM') { child.exitCode = 0; handlers.exit(); } },
});
process.stdout.write(JSON.stringify({result, calls}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result, {"result": "terminated", "calls": [[-42, "SIGTERM"]]})

    def test_probe_ready_fixture_and_protocol_mismatch_are_distinct(self) -> None:
        script = """
import { buildProbe } from './reddit-opportunity-radar-plugin/adapter/doctor.mjs';
import { errorEvent, parseSingleRequest } from './reddit-opportunity-radar-plugin/adapter/protocol.mjs';
const ready = buildProbe({packageRoot: './reddit-opportunity-radar-plugin', runtimeProvisioned: true});
let mismatch;
try { parseSingleRequest(JSON.stringify({schemaVersion: 'workbench.process-request/v0'})); }
catch (error) { mismatch = errorEvent(error); }
process.stdout.write(JSON.stringify({ready: ready.status, mismatch: mismatch.code}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), {"ready": "ready", "mismatch": "RADAR_REQUEST_INVALID"})

    def test_result_event_digest_and_safe_redaction_keep_ids(self) -> None:
        script = """
import { AdapterError } from './reddit-opportunity-radar-plugin/adapter/errors.mjs';
import { errorEvent, resultEvent } from './reddit-opportunity-radar-plugin/adapter/protocol.mjs';
const request = {requestId: 'request-001', jobId: 'job-001'};
const result = resultEvent(request, {stage: 'analysis', outcome: 'waiting', nextStage: 'review', waitingFor: 'human-review'}, [{relativePath: 'b.json'}, {relativePath: 'a.json'}]);
const error = errorEvent(new AdapterError('RADAR_REQUEST_INVALID', '/private/var/folders/secret/sk-abcdefghijklmnopqrstuvwxyz'), request);
process.stdout.write(JSON.stringify({type: result.type, requestId: result.requestId, jobId: result.jobId, digest: result.resultDigest, redacted: error.message}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["type"], "result")
        self.assertEqual(result["requestId"], "request-001")
        self.assertEqual(result["jobId"], "job-001")
        self.assertRegex(result["digest"], r"^sha256:[0-9a-f]{64}$")
        self.assertNotIn("/private/var", result["redacted"])
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", result["redacted"])

    def test_cancel_escalates_and_missing_ownership_is_orphaned(self) -> None:
        script = """
import { markProcessOwnership, terminateProcessGroup } from './reddit-opportunity-radar-plugin/adapter/process-tree.mjs';
const calls = [];
const handlers = {};
const child = {pid: 43, exitCode: null, signalCode: null, once: (name, fn) => { handlers[name] = fn; }};
const ownership = markProcessOwnership(child, 'owner-nonce-000002');
let first = true;
const result = await terminateProcessGroup(child, {
  graceMs: 1,
  ownership,
  killProcess: (pid, signal) => { calls.push([pid, signal]); if (!first) { child.exitCode = 0; handlers.exit(); } first = false; },
});
let orphan;
try { await terminateProcessGroup({...child, [Object.getOwnPropertySymbols(child)[0]]: undefined}, {ownership}); }
catch (error) { orphan = error.code; }
process.stdout.write(JSON.stringify({result, calls, orphan}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            json.loads(completed.stdout),
            {"result": "terminated", "calls": [[-43, "SIGTERM"], [-43, "SIGKILL"]], "orphan": "RADAR_PROCESS_ORPHANED"},
        )

    def test_package_has_no_view_commit_or_business_history(self) -> None:
        manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["kinds"], ["tool"])
        self.assertNotIn("views", manifest)
        self.assertFalse(any(path.is_symlink() for path in PLUGIN.rglob("*")))
        names = {path.name for path in PLUGIN.rglob("*")}
        self.assertNotIn("candidates.csv", names)
        self.assertNotIn("reviewed-candidates.numbers", names)
        for path in PLUGIN.rglob("*"):
            if path.is_file():
                content = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotRegex(content, r"/(?:Users|home)/[A-Za-z0-9._-]+")
                self.assertNotRegex(content, r"\b(?:sk|gh[pousr]|xox[baprs])_[A-Za-z0-9_-]{20,}\b")

    def test_manifest_and_domain_gate_validation_are_fail_closed(self) -> None:
        script = """
import { validatePluginManifest } from './reddit-opportunity-radar-plugin/adapter/manifest.mjs';
import { validateDomainReceipt } from './reddit-opportunity-radar-plugin/adapter/domain-gates.mjs';
const manifest = validatePluginManifest('./reddit-opportunity-radar-plugin');
const receipt = {
  batch_id: 'batch-001',
  config: {real_data_acceptance: true},
  output_gate: {passed: true},
  counts: {card_count: 5},
  files: ['manifest.json'],
};
const outputs = [manifest.id, validateDomainReceipt('analysis', receipt, {batchId: 'batch-001'}).batch_id];
for (const broken of [{...receipt, output_gate: {passed: false}}, {...receipt, batch_id: 'other-batch'}]) {
  try { validateDomainReceipt('analysis', broken, {batchId: 'batch-001'}); outputs.push('unexpected'); }
  catch (error) { outputs.push(error.code); }
}
process.stdout.write(JSON.stringify(outputs));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            json.loads(completed.stdout),
            ["reddit-opportunity-radar", "batch-001", "RADAR_GATE_FAILED", "RADAR_GATE_FAILED"],
        )

    def test_publication_composes_domain_gate_and_artifact_digest_checks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "manifest.json"
            content = '{"schemaVersion":"radar.manifest/v1"}\n'
            artifact.write_text(content, encoding="utf-8")
            digest = f"sha256:{hashlib.sha256(content.encode()).hexdigest()}"
            script = f"""
import {{ validateStagePublication }} from './reddit-opportunity-radar-plugin/adapter/publication.mjs';
const root = {json.dumps(str(root))};
const receipt = {{batch_id: 'batch-001', config: {{real_data_acceptance: true}}, output_gate: {{passed: true}}, counts: {{card_count: 5}}, files: ['manifest.json']}};
const artifact = {{relativePath: 'manifest.json', sha256: {json.dumps(digest)}, size: 38, mime: 'application/json', schemaVersion: 'radar.manifest/v1'}};
const outputs = [];
try {{ validateStagePublication({{stage: 'analysis', batchId: 'batch-001', receipt, artifactRoot: root, artifacts: [artifact]}}); outputs.push('ok'); }} catch (error) {{ outputs.push(error.code); }}
try {{ validateStagePublication({{stage: 'analysis', batchId: 'batch-001', receipt, artifactRoot: root, artifacts: [{{...artifact, sha256: 'sha256:' + '0'.repeat(64)}}]}}); outputs.push('unexpected'); }} catch (error) {{ outputs.push(error.code); }}
try {{ validateStagePublication({{stage: 'analysis', batchId: 'batch-001', receipt: {{...receipt, output_gate: {{passed: false}}}}, artifactRoot: root, artifacts: [artifact]}}); outputs.push('unexpected'); }} catch (error) {{ outputs.push(error.code); }}
process.stdout.write(JSON.stringify(outputs));
"""
            completed = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(completed.stdout), ["ok", "RADAR_RESULT_DIGEST_MISMATCH", "RADAR_GATE_FAILED"])


if __name__ == "__main__":
    unittest.main()
