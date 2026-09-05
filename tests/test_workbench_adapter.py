from __future__ import annotations

import csv
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "reddit-opportunity-radar-plugin"
ADAPTER = PLUGIN / "bin" / "radar-adapter.mjs"
CSV_FIELDS = [
    "title", "url", "subreddit", "text", "source", "channel", "original_query",
    "discovery_method", "batch_id", "collected_at", "review_status",
    "access_status", "score", "comments", "created_at",
]


def real_python311() -> str | None:
    """A real, already-installed system Python 3.11 -- not this package's own
    resolvePython311() (this must stay an independent check, or a bug in the
    resolver could make itself invisible by skipping every test that would
    catch it)."""
    for candidate in (shutil.which("python3.11"), "/opt/homebrew/bin/python3.11", "/usr/local/bin/python3.11"):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def synthetic_candidate_rows(batch_id: str, count: int = 80) -> list[dict]:
    """Extends tests/test_pipeline.py's fixture_rows() pattern (already
    proven to publish real opportunity cards through the real CLI) up to
    `count` rows -- buildFixedArgv fixes --minimum-count/--maximum-count at
    80/120, so a real run-analysis invocation needs at least 80 real,
    distinct-URL candidates to pass the CLI's own Gate, not just 15."""
    groups = [
        ("bookkeeping", "Client document collection", "I collect client documents and receipts every month."),
        ("freelance", "Invoice billing", "I manage invoices and billing after every project."),
        ("shopify", "Inventory tracking", "I track inventory and stock manually before replenishment."),
        ("EtsySellers", "Order shipments", "I track orders and shipments across a spreadsheet."),
        ("marketing", "Content approval", "I wait for client approval before publishing content."),
    ]
    per_group = -(-count // len(groups))
    rows = []
    index = 0
    for subreddit, title, summary in groups:
        for member in range(per_group):
            if len(rows) >= count:
                break
            index += 1
            rows.append({
                "title": f"{title} example {member}",
                "url": f"https://reddit.com/r/{subreddit}/comments/{index:04x}/synthetic-thread/",
                "subreddit": subreddit,
                "text": summary,
                "source": "synthetic-fixture",
                "channel": "manual-import",
                "original_query": title.lower(),
                "discovery_method": "synthetic-fixture",
                "batch_id": batch_id,
                "collected_at": "2026-08-10T00:00:00+00:00",
                "review_status": "reviewed",
                "access_status": "accessible",
                "score": 40 + member,
                "comments": 8 + member,
                "created_at": "2026-08-09T00:00:00+00:00",
            })
    return rows


def write_candidates_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def request_payload(**overrides: object) -> dict[str, object]:
    # `bindings`/`inputBindings` carry the real host's resolved absolute paths
    # (Obsidian repo tool-contract.mjs's validateToolRequest: any non-empty
    # string up to 4096 chars, no "binding:" prefix format) -- the opaque
    # bindingId travels separately in `bindingRefs`. Every real process-jsonl
    # invoke request also currently includes `projection`/`sandbox` because
    # the host forces requiresMaterializedProjection=true for all such
    # plugins (runtime-port.mjs), not only ones opting into
    # filesystemBoundary: 'materialized-sandbox-v1'.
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
            "history": "/history",
        },
        "bindingRefs": {
            "history": "binding_" + "a" * 24,
        },
        "inputBindings": {},
        "projection": {
            "schemaVersion": "workbench.materialized-projection/v1",
            "inputs": {},
            "outputs": {"history": "/history"},
        },
        "sandbox": {
            "inputRoot": "/sandbox/inputs",
            "outputRoot": "/sandbox/outputs",
            "outputRoots": {"history": "/history"},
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
    def test_probe_is_read_only_and_reports_runtime_readiness_honestly(self) -> None:
        # The probe now really checks for a usable Python 3.11 (resolvePython311())
        # instead of a hardcoded `runtimeProvisioned: false` -- it must report
        # "ready" when this host actually has one (as this dev/test host does),
        # and "degraded" only when it genuinely doesn't. Either way it must
        # still be a read-only check.
        before = sorted(str(path.relative_to(PLUGIN)) for path in PLUGIN.rglob("*") if path.is_file()) if PLUGIN.exists() else []
        completed = run_adapter("", "--workbench-probe")
        after = sorted(str(path.relative_to(PLUGIN)) for path in PLUGIN.rglob("*") if path.is_file()) if PLUGIN.exists() else []

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        self.assertEqual(before, after)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        probe = json.loads(lines[0])
        self.assertEqual(probe["protocolVersion"], "workbench.process-jsonl/v1")
        if real_python311():
            self.assertEqual(probe["status"], "ready")
            self.assertNotIn("code", probe)
        else:
            self.assertEqual(probe["status"], "degraded")
            self.assertEqual(probe["code"], "RADAR_RUNTIME_PROVISION_REQUIRED")

    def _inspect_history_payload(self, input_root: Path, **input_overrides: object) -> dict[str, object]:
        # inspect-history is invoked through the host's separate
        # tool.job.inspect/radar.inspect-history capability/command pair (not
        # a continuation of the tool.job.start/radar.run-analysis job), and
        # it is read-only -- unlike the other four kinds it needs no
        # `bindings` output root a Job would publish artifacts into, only a
        # real `inputBindings.history` to read.
        return request_payload(
            capability="tool.job.inspect",
            command="radar.inspect-history",
            input={"kind": "inspect-history", **input_overrides},
            bindings={"history": str(input_root)},
            inputBindings={"history": str(input_root)},
            projection={
                "schemaVersion": "workbench.materialized-projection/v1",
                "inputs": {"history": str(input_root)},
                "outputs": {"history": str(input_root)},
            },
            sandbox={
                "inputRoot": str(input_root),
                "outputRoot": str(input_root),
                "outputRoots": {},
            },
        )

    def test_real_inspect_history_lists_every_materialized_batch(self) -> None:
        # Real end-to-end: bin/radar-adapter.mjs -> run-inspect-history.mjs
        # reading real files under a real inputBindings.history directory --
        # no Python subprocess, no mock. Two real batches, only one of which
        # has files under "run" and "review"; a third, non-batch-shaped
        # directory must not be misread as a batch.
        with tempfile.TemporaryDirectory() as tmpdir:
            batches_dir = Path(tmpdir) / "batches"
            (batches_dir / "batch-001" / "run").mkdir(parents=True)
            (batches_dir / "batch-001" / "run" / "opportunity_cards.json").write_text("[]")
            (batches_dir / "batch-001" / "review").mkdir(parents=True)
            (batches_dir / "batch-001" / "review" / "review-summary.json").write_text("{}")
            (batches_dir / "batch-002" / "collection").mkdir(parents=True)
            (batches_dir / "batch-002" / "collection" / "candidates.csv").write_text("a,b\n")
            (batches_dir / "Not_A_Batch_Id").mkdir(parents=True)

            payload = self._inspect_history_payload(Path(tmpdir))
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "result"], completed.stdout)
            result = events[1]["result"]
            self.assertEqual(result["outcome"], "succeeded")
            self.assertEqual(result["artifacts"], [])
            batches = result["domainReceipt"]["batches"]
            # Stage order follows STAGE_DIRS's fixed pipeline order
            # (collection/run/review/validation/acceptance), not alphabetical.
            self.assertEqual(
                batches,
                [
                    {"batchId": "batch-001", "stages": ["run", "review"]},
                    {"batchId": "batch-002", "stages": ["collection"]},
                ],
            )
            self.assertRegex(events[1]["resultDigest"], r"^[0-9a-f]{64}$")

    def test_real_inspect_history_reports_one_batchs_files_by_stage(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            batch_dir = Path(tmpdir) / "batches" / "batch-001"
            (batch_dir / "run").mkdir(parents=True)
            (batch_dir / "run" / "manifest.json").write_text("{}")
            (batch_dir / "run" / "opportunity_cards.json").write_text("[]")

            payload = self._inspect_history_payload(Path(tmpdir), batchId="batch-001")
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "result"], completed.stdout)
            batch = events[1]["result"]["domainReceipt"]["batch"]
            self.assertEqual(batch["batchId"], "batch-001")
            self.assertEqual(batch["stages"], {"run": ["manifest.json", "opportunity_cards.json"]})

    def test_real_inspect_history_rejects_a_missing_batch_without_leaking_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "batches").mkdir()
            payload = self._inspect_history_payload(Path(tmpdir), batchId="does-not-exist")
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "error"])
            self.assertEqual(events[1]["code"], "RADAR_BATCH_NOT_FOUND")
            self.assertNotIn("/Users/", events[1]["message"])
            self.assertNotIn(tmpdir, events[1]["message"])

    def test_inspect_history_batch_id_is_still_validated_before_reaching_the_filesystem(self) -> None:
        # The generic input.batchId pattern check in validateInput() must
        # reject a path-traversal attempt before run-inspect-history.mjs ever
        # touches the filesystem -- this is upstream of, and independent from,
        # that file's own regex re-check.
        payload = request_payload(
            capability="tool.job.inspect",
            command="radar.inspect-history",
            input={"kind": "inspect-history", "batchId": "../../etc"},
        )
        completed = run_adapter(json.dumps(payload) + "\n")

        self.assertEqual(completed.returncode, 0, completed.stderr)
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual([event["type"] for event in events], ["error"])
        self.assertEqual(events[0]["code"], "RADAR_REQUEST_INVALID")

    @unittest.skipUnless(real_python311(), "no real system Python 3.11 interpreter found on this host")
    def test_real_run_analysis_executes_python_and_emits_a_waiting_result(self) -> None:
        # This is the real, wired execution path (bin/radar-adapter.mjs ->
        # buildFixedArgv -> spawnFixedProcess -> real `python -m
        # src.reddit_radar.cli run-mvp` -> real domain-Gate + artifact-digest
        # validation -> a real process-jsonl result event) -- not a mock.
        #
        # input_root and output_root are deliberately TWO SEPARATE
        # directories, matching the real host's materialized-projection
        # contract (stage-projection.mjs): request.inputBindings.<name> is a
        # read-only copy of only what manifest.json's projectionPolicy
        # declares for this stage, and request.bindings.<name> is a fresh,
        # empty tree for this invocation's own new output -- the host never
        # hands the adapter one shared directory for both. A prior version
        # of this test used a single shared directory and would not have
        # caught the real bug this was written to catch.
        with tempfile.TemporaryDirectory() as tmpdir:
            input_root = Path(tmpdir) / "inputs"
            output_root = Path(tmpdir) / "outputs"
            output_root.mkdir()
            # Must match request_payload()'s default input.batchId exactly --
            # buildFixedArgv derives the CLI's --batch-id from the request, and
            # the CSV rows' own batch_id column must agree with it too (the
            # domain CLI itself rejects a row whose batch_id doesn't match).
            batch_id = "batch-001"
            collection_dir = input_root / "batches" / batch_id / "collection"
            collection_dir.mkdir(parents=True)
            write_candidates_csv(collection_dir / "candidates.csv", synthetic_candidate_rows(batch_id))

            payload = request_payload(
                bindings={"history": str(output_root)},
                inputBindings={"history": str(input_root)},
                projection={
                    "schemaVersion": "workbench.materialized-projection/v1",
                    "inputs": {"history": str(input_root)},
                    "outputs": {"history": str(output_root)},
                },
                sandbox={
                    "inputRoot": str(Path(tmpdir) / "sandbox-inputs"),
                    "outputRoot": str(Path(tmpdir) / "sandbox-outputs"),
                    "outputRoots": {"history": str(output_root)},
                },
            )
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "result"], completed.stdout)
            result_event = events[1]
            result = result_event["result"]
            self.assertEqual(result["outcome"], "waiting")
            self.assertEqual(result["waitingFor"], "human-review")
            self.assertEqual(result["nextStage"], "review")
            self.assertTrue(result["domainReceipt"]["output_gate"]["passed"])
            self.assertGreaterEqual(result["domainReceipt"]["counts"]["card_count"], 5)
            # relativePath is relative to the full materialized outputRoot
            # (request.bindings.history), not this stage's own subdirectory --
            # it must match the manifest's declaredOutputs glob
            # ("batches/*/run/**") on the real host.
            self.assertIn(f"batches/{batch_id}/run/opportunity_cards.json", {item["relativePath"] for item in result["artifacts"]})
            for artifact in result["artifacts"]:
                self.assertRegex(artifact["artifactId"], r"^[A-Za-z0-9._:@/-]{1,240}$")
                self.assertRegex(artifact["bindingId"], r"^binding_[a-f0-9]{24,64}$")
                self.assertRegex(artifact["digest"], r"^[0-9a-f]{64}$")
                target = output_root / artifact["relativePath"]
                self.assertEqual(target.stat().st_size, artifact["size"])
            # Bare hex, matching the real host's own resultDigest(event.result).
            self.assertRegex(result_event["resultDigest"], r"^[0-9a-f]{64}$")

    @unittest.skipUnless(real_python311(), "no real system Python 3.11 interpreter found on this host")
    def test_real_validate_review_executes_python_and_emits_a_waiting_result(self) -> None:
        # Real end to end: run the real run-mvp CLI directly (matching this
        # project's own test convention, e.g. tests/test_review_cli.py) to
        # produce a real opportunity_cards.json, "publish" it into a shared
        # history root (simulating what the real host does after the analysis
        # stage's own Result Gate accepts it), write real decisions.json/
        # observations.json into the batch's inputs/review/ directory
        # (simulating what materializeStageProjection would have written from
        # two real DecisionReceipts), then drive the real wired adapter for
        # radar.validate-review with separate input/output roots.
        with tempfile.TemporaryDirectory() as tmpdir:
            batch_id = "batch-001"
            history_root = Path(tmpdir) / "history"
            analysis_input = Path(tmpdir) / "analysis-inputs"
            analysis_output = Path(tmpdir) / "analysis-outputs"
            collection_dir = analysis_input / "batches" / batch_id / "collection"
            collection_dir.mkdir(parents=True)
            write_candidates_csv(collection_dir / "candidates.csv", synthetic_candidate_rows(batch_id))
            run_dir = analysis_output / "batches" / batch_id / "run"
            run_dir.parent.mkdir(parents=True)
            result = subprocess.run(
                [
                    real_python311(), "-B", "-m", "src.reddit_radar.cli", "run-mvp",
                    "--input", str(collection_dir / "candidates.csv"),
                    "--batch-id", batch_id,
                    "--output-dir", str(run_dir),
                    "--limit", "10", "--require-real-data",
                    "--minimum-count", "80", "--maximum-count", "120",
                    "--rules", str(PLUGIN / "tool" / "config" / "signals.json"),
                    "--cluster-rules", str(PLUGIN / "tool" / "config" / "cluster_rules.json"),
                    "--sources", str(PLUGIN / "tool" / "config" / "sources.json"),
                    "--adapter", "manual",
                ],
                cwd=PLUGIN / "tool", capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            cards_path = run_dir / "opportunity_cards.json"
            run_digest = hashlib.sha256(cards_path.read_bytes()).hexdigest()

            # "Publish" the analysis stage's real output into the shared
            # history root -- this is what the real host's Result Gate +
            # artifact publish step does after accepting a completed stage.
            published_run_dir = history_root / "batches" / batch_id / "run"
            published_run_dir.parent.mkdir(parents=True)
            shutil.copytree(run_dir, published_run_dir)

            cards = json.loads(cards_path.read_text(encoding="utf-8"))
            decisions_dir = history_root / "batches" / batch_id / "inputs" / "review"
            decisions_dir.mkdir(parents=True)
            reviewed_at = "2026-08-14T00:00:00+00:00"
            decisions = [
                {
                    "card_id": card["card_id"], "cluster_id": card["cluster_id"],
                    # "collect-more-evidence" for a low-scored card is an
                    # upward override the CLI's own Gate rejects without an
                    # explicit override record -- "discard" is the neutral
                    # (non-upgrading) action for everything not selected.
                    "action": "validate" if index < 2 else "discard",
                    # Must literally contain "owner preference unknown" --
                    # the CLI's Gate requires this exact justification phrase
                    # whenever personal_interest is scored 1.
                    "rationale": "Specific review finds a repeatable workflow; owner preference unknown and buyer proof is incomplete.",
                    "reviewed_at": reviewed_at, "reviewer": "owner",
                    "cluster_assessment": {"assessment": "coherent", "rationale": "Single persona per cluster.", "false_merge_urls": [], "missed_merge_cluster_ids": []},
                    "evidence_assessment": {"independent_url_count": 3, "specific_workflow": True, "workaround_present": True, "buyer_signal": False, "payment_signal": False, "counterevidence": [], "risks": []},
                    "scorecard": {dimension: 2 if index < 2 else 1 for dimension in ("pain", "feasibility", "distribution", "monetization", "personal_interest", "technical_fit", "evidence_quality", "compliance_risk")},
                    "overrides": {},
                    "next_validation_reason": "Interview users about frequency and budget.",
                }
                for index, card in enumerate(cards)
            ]
            # The CLI's Gate requires at least 5 observations.
            observations = [
                {"type": kind, "finding": f"Formal review finding for {kind}.", "evidence_ref": f"{cards[0]['card_id']}", "proposed_change": "Keep the current Gate and collect targeted evidence."}
                for kind in ("scoring", "clustering", "template", "channel", "scoring")
            ]
            (decisions_dir / "decisions.json").write_text(json.dumps(decisions), encoding="utf-8")
            (decisions_dir / "observations.json").write_text(json.dumps(observations), encoding="utf-8")

            review_output = Path(tmpdir) / "review-outputs"
            # command/capability stay at request_payload()'s defaults -- see
            # the note in test_still_blocked_command_emits_accepted_then_safe_runtime_error.
            payload = request_payload(
                input={"kind": "validate-review", "batchId": batch_id, "expectedRunDigest": run_digest},
                bindings={"history": str(review_output)},
                inputBindings={"history": str(history_root)},
                projection={
                    "schemaVersion": "workbench.materialized-projection/v1",
                    "inputs": {"history": str(history_root)},
                    "outputs": {"history": str(review_output)},
                },
                sandbox={
                    "inputRoot": str(Path(tmpdir) / "sandbox-inputs"),
                    "outputRoot": str(Path(tmpdir) / "sandbox-outputs"),
                    "outputRoots": {"history": str(review_output)},
                },
            )
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "result"], completed.stdout)
            result_event = events[1]
            result = result_event["result"]
            self.assertEqual(result["outcome"], "waiting")
            self.assertEqual(result["waitingFor"], "confirmation")
            self.assertEqual(result["nextStage"], "validation")
            self.assertTrue(result["domainReceipt"]["gate_passed"])
            self.assertEqual(result["domainReceipt"]["coverage"]["cards"], result["domainReceipt"]["coverage"]["decisions"])
            self.assertEqual(len(result["domainReceipt"]["selected_card_ids"]), 2)
            relative_paths = {item["relativePath"] for item in result["artifacts"]}
            stage_prefix = f"batches/{batch_id}/review"
            self.assertEqual(relative_paths, {f"{stage_prefix}/review-decisions.json", f"{stage_prefix}/review-summary.json", f"{stage_prefix}/review-summary.md"})
            for artifact in result["artifacts"]:
                self.assertRegex(artifact["digest"], r"^[0-9a-f]{64}$")
            self.assertRegex(result_event["resultDigest"], r"^[0-9a-f]{64}$")

    def test_real_validate_review_rejects_a_stale_expected_run_digest(self) -> None:
        # The Gate-bypass check: a reviewer must be looking at the exact
        # cards the analysis stage really published, not a substituted copy.
        with tempfile.TemporaryDirectory() as tmpdir:
            batch_id = "batch-001"
            history_root = Path(tmpdir) / "history"
            run_dir = history_root / "batches" / batch_id / "run"
            run_dir.mkdir(parents=True)
            (run_dir / "opportunity_cards.json").write_text("[]", encoding="utf-8")
            review_output = Path(tmpdir) / "review-outputs"
            payload = request_payload(
                input={"kind": "validate-review", "batchId": batch_id, "expectedRunDigest": "0" * 64},
                bindings={"history": str(review_output)},
                inputBindings={"history": str(history_root)},
            )
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "error"])
            self.assertEqual(events[1]["code"], "RADAR_RESULT_DIGEST_MISMATCH")

    @unittest.skipUnless(real_python311(), "no real system Python 3.11 interpreter found on this host")
    def test_real_prepare_validation_executes_python_and_emits_a_waiting_result(self) -> None:
        # Real end to end, chaining all three real CLIs the way a real job
        # actually would: run-mvp -> review-decisions-validate ->
        # prepare-validation, "publishing" each stage's real output into a
        # shared history root (simulating what the real host's Result Gate +
        # artifact publish step does after accepting each stage), then
        # driving the real wired adapter for radar.prepare-validation with
        # separate input/output roots. No DecisionReceipt is needed here --
        # unlike review, every input this stage needs is a machine-published
        # artifact from a prior accepted stage.
        with tempfile.TemporaryDirectory() as tmpdir:
            batch_id = "batch-001"
            history_root = Path(tmpdir) / "history"
            analysis_input = Path(tmpdir) / "analysis-inputs"
            analysis_output = Path(tmpdir) / "analysis-outputs"
            collection_dir = analysis_input / "batches" / batch_id / "collection"
            collection_dir.mkdir(parents=True)
            write_candidates_csv(collection_dir / "candidates.csv", synthetic_candidate_rows(batch_id))
            run_dir = analysis_output / "batches" / batch_id / "run"
            run_dir.parent.mkdir(parents=True)
            analysis_result = subprocess.run(
                [
                    real_python311(), "-B", "-m", "src.reddit_radar.cli", "run-mvp",
                    "--input", str(collection_dir / "candidates.csv"),
                    "--batch-id", batch_id,
                    "--output-dir", str(run_dir),
                    "--limit", "10", "--require-real-data",
                    "--minimum-count", "80", "--maximum-count", "120",
                    "--rules", str(PLUGIN / "tool" / "config" / "signals.json"),
                    "--cluster-rules", str(PLUGIN / "tool" / "config" / "cluster_rules.json"),
                    "--sources", str(PLUGIN / "tool" / "config" / "sources.json"),
                    "--adapter", "manual",
                ],
                cwd=PLUGIN / "tool", capture_output=True, text=True, check=False,
            )
            self.assertEqual(analysis_result.returncode, 0, analysis_result.stderr)
            published_run_dir = history_root / "batches" / batch_id / "run"
            published_run_dir.parent.mkdir(parents=True)
            shutil.copytree(run_dir, published_run_dir)

            cards = json.loads((published_run_dir / "opportunity_cards.json").read_text(encoding="utf-8"))
            decisions_dir = history_root / "batches" / batch_id / "inputs" / "review"
            decisions_dir.mkdir(parents=True)
            reviewed_at = "2026-08-15T00:00:00+00:00"
            decisions = [
                {
                    "card_id": card["card_id"], "cluster_id": card["cluster_id"],
                    "action": "validate" if index < 2 else "discard",
                    "rationale": "Specific review finds a repeatable workflow; owner preference unknown and buyer proof is incomplete.",
                    "reviewed_at": reviewed_at, "reviewer": "owner",
                    "cluster_assessment": {"assessment": "coherent", "rationale": "Single persona per cluster.", "false_merge_urls": [], "missed_merge_cluster_ids": []},
                    "evidence_assessment": {"independent_url_count": 3, "specific_workflow": True, "workaround_present": True, "buyer_signal": False, "payment_signal": False, "counterevidence": [], "risks": []},
                    "scorecard": {dimension: 2 if index < 2 else 1 for dimension in ("pain", "feasibility", "distribution", "monetization", "personal_interest", "technical_fit", "evidence_quality", "compliance_risk")},
                    "overrides": {},
                    "next_validation_reason": "Interview users about frequency and budget.",
                }
                for index, card in enumerate(cards)
            ]
            observations = [
                {"type": kind, "finding": f"Formal review finding for {kind}.", "evidence_ref": f"{cards[0]['card_id']}", "proposed_change": "Keep the current Gate and collect targeted evidence."}
                for kind in ("scoring", "clustering", "template", "channel", "scoring")
            ]
            decisions_path = Path(tmpdir) / "decisions.json"
            observations_path = Path(tmpdir) / "observations.json"
            decisions_path.write_text(json.dumps(decisions), encoding="utf-8")
            observations_path.write_text(json.dumps(observations), encoding="utf-8")

            review_dir = analysis_output.parent / "review-cli-output" / "batches" / batch_id / "review"
            review_dir.parent.mkdir(parents=True)
            review_result = subprocess.run(
                [
                    real_python311(), "-B", "-m", "src.reddit_radar.cli", "review-decisions-validate",
                    "--cards", str(published_run_dir / "opportunity_cards.json"),
                    "--decisions", str(decisions_path),
                    "--observations", str(observations_path),
                    "--output-dir", str(review_dir),
                ],
                cwd=PLUGIN / "tool", capture_output=True, text=True, check=False,
            )
            self.assertEqual(review_result.returncode, 0, review_result.stderr)
            published_review_dir = history_root / "batches" / batch_id / "review"
            shutil.copytree(review_dir, published_review_dir)
            review_summary_digest = hashlib.sha256((published_review_dir / "review-summary.json").read_bytes()).hexdigest()

            validation_output = Path(tmpdir) / "validation-outputs"
            payload = request_payload(
                input={"kind": "prepare-validation", "batchId": batch_id, "expectedReviewDigest": review_summary_digest},
                bindings={"history": str(validation_output)},
                inputBindings={"history": str(history_root)},
                projection={
                    "schemaVersion": "workbench.materialized-projection/v1",
                    "inputs": {"history": str(history_root)},
                    "outputs": {"history": str(validation_output)},
                },
                sandbox={
                    "inputRoot": str(Path(tmpdir) / "sandbox-inputs"),
                    "outputRoot": str(Path(tmpdir) / "sandbox-outputs"),
                    "outputRoots": {"history": str(validation_output)},
                },
            )
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "result"], completed.stdout)
            result_event = events[1]
            result = result_event["result"]
            self.assertEqual(result["outcome"], "waiting")
            self.assertEqual(result["waitingFor"], "confirmation")
            self.assertEqual(result["nextStage"], "acceptance")
            self.assertTrue(result["domainReceipt"]["gate_passed"])
            self.assertEqual(result["domainReceipt"]["pack_count"], 2)
            self.assertEqual(len(result["domainReceipt"]["selected_card_ids"]), 2)
            stage_prefix = f"batches/{batch_id}/validation"
            relative_paths = {item["relativePath"] for item in result["artifacts"]}
            self.assertIn(f"{stage_prefix}/manifest.json", relative_paths)
            self.assertIn(f"{stage_prefix}/index.md", relative_paths)
            for artifact in result["artifacts"]:
                self.assertRegex(artifact["digest"], r"^[0-9a-f]{64}$")
            self.assertRegex(result_event["resultDigest"], r"^[0-9a-f]{64}$")

    def test_real_prepare_validation_rejects_a_stale_expected_review_digest(self) -> None:
        # The Gate-bypass check: a validator must be packaging the exact
        # review that was really accepted, not a substituted copy.
        with tempfile.TemporaryDirectory() as tmpdir:
            batch_id = "batch-001"
            history_root = Path(tmpdir) / "history"
            review_dir = history_root / "batches" / batch_id / "review"
            review_dir.mkdir(parents=True)
            (review_dir / "review-summary.json").write_text("{}", encoding="utf-8")
            validation_output = Path(tmpdir) / "validation-outputs"
            payload = request_payload(
                input={"kind": "prepare-validation", "batchId": batch_id, "expectedReviewDigest": "0" * 64},
                bindings={"history": str(validation_output)},
                inputBindings={"history": str(history_root)},
            )
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "error"])
            self.assertEqual(events[1]["code"], "RADAR_RESULT_DIGEST_MISMATCH")

    @unittest.skipUnless(real_python311(), "no real system Python 3.11 interpreter found on this host")
    def test_real_run_acceptance_executes_python_and_emits_a_succeeded_result(self) -> None:
        # Real end to end, but sourced from the existing real, already
        # mutually-consistent production fixture (the same one
        # tests/test_acceptance.py verifies directly) rather than a freshly
        # chained synthetic run: accept_mvp's review Gate hard-requires
        # exactly 10 cards/decisions, which the shared
        # synthetic_candidate_rows() fixture (tuned for the review/validation
        # adapter tests, which only need 1-3 selected cards, not an exact
        # count) does not produce. Reusing the real fixture keeps this test
        # about the ADAPTER's own wiring (expectedValidationDigest check,
        # real subprocess invocation, artifact publication) rather than
        # re-deriving a synthetic dataset that happens to cluster into
        # exactly 10 cards.
        real_batch = "mvp-real-2026-08-10-01"
        real_raw = PLUGIN.parent / "data" / "raw" / real_batch
        real_processed = PLUGIN.parent / "data" / "processed" / real_batch
        with tempfile.TemporaryDirectory() as tmpdir:
            history_root = Path(tmpdir) / "history"
            batch_dir = history_root / "batches" / real_batch
            shutil.copytree(real_raw, batch_dir / "collection")
            shutil.copytree(real_processed, batch_dir / "run")
            shutil.move(str(batch_dir / "run" / "review"), str(batch_dir / "review"))
            shutil.move(str(batch_dir / "run" / "validation"), str(batch_dir / "validation"))
            expected_validation_digest = hashlib.sha256((batch_dir / "validation" / "manifest.json").read_bytes()).hexdigest()

            acceptance_output = Path(tmpdir) / "acceptance-outputs"
            payload = request_payload(
                input={"kind": "run-acceptance", "batchId": real_batch, "expectedValidationDigest": expected_validation_digest},
                bindings={"history": str(acceptance_output)},
                inputBindings={"history": str(history_root)},
                projection={
                    "schemaVersion": "workbench.materialized-projection/v1",
                    "inputs": {"history": str(history_root)},
                    "outputs": {"history": str(acceptance_output)},
                },
                sandbox={
                    "inputRoot": str(Path(tmpdir) / "sandbox-inputs"),
                    "outputRoot": str(Path(tmpdir) / "sandbox-outputs"),
                    "outputRoots": {"history": str(acceptance_output)},
                },
            )
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "result"], completed.stdout)
            result_event = events[1]
            result = result_event["result"]
            self.assertEqual(result["outcome"], "succeeded")
            self.assertIsNone(result["waitingFor"])
            self.assertTrue(result["domainReceipt"]["passed"], result["domainReceipt"])
            for gate_name in ("collection", "run", "review", "validation", "python", "history"):
                self.assertTrue(result["domainReceipt"]["gates"][gate_name]["passed"], (gate_name, result["domainReceipt"]["gates"][gate_name]))
            stage_prefix = f"batches/{real_batch}/acceptance"
            relative_paths = {item["relativePath"] for item in result["artifacts"]}
            self.assertEqual(relative_paths, {f"{stage_prefix}/mvp-acceptance.json"})
            for artifact in result["artifacts"]:
                self.assertRegex(artifact["digest"], r"^[0-9a-f]{64}$")
            self.assertRegex(result_event["resultDigest"], r"^[0-9a-f]{64}$")

    def test_real_run_acceptance_rejects_a_stale_expected_validation_digest(self) -> None:
        # The Gate-bypass check: an acceptance run must be looking at the
        # exact validation pack set that was really accepted, not a
        # substituted copy.
        with tempfile.TemporaryDirectory() as tmpdir:
            batch_id = "batch-001"
            history_root = Path(tmpdir) / "history"
            validation_dir = history_root / "batches" / batch_id / "validation"
            validation_dir.mkdir(parents=True)
            (validation_dir / "manifest.json").write_text("{}", encoding="utf-8")
            acceptance_output = Path(tmpdir) / "acceptance-outputs"
            payload = request_payload(
                input={"kind": "run-acceptance", "batchId": batch_id, "expectedValidationDigest": "0" * 64},
                bindings={"history": str(acceptance_output)},
                inputBindings={"history": str(history_root)},
            )
            completed = run_adapter(json.dumps(payload) + "\n")

            self.assertEqual(completed.returncode, 0, completed.stderr)
            events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            self.assertEqual([event["type"] for event in events], ["accepted", "error"])
            self.assertEqual(events[1]["code"], "RADAR_RESULT_DIGEST_MISMATCH")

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

        # A real absolute path is now a VALID bindings value (the host sends
        # real resolved paths, not an opaque "binding:xxx" reference) -- an
        # empty string is what must still be rejected.
        path_input = request_payload(bindings={"history": ""})
        completed = run_adapter(json.dumps(path_input) + "\n")
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual([event["type"] for event in events], ["error"])
        self.assertEqual(events[0]["code"], "RADAR_BINDING_INVALID")

    def test_fixed_analysis_argv_is_derived_from_trusted_context(self) -> None:
        # inputRoot/outputRoot are deliberately two different directories --
        # matching the real host's materialized-projection contract, which
        # never hands the adapter one shared directory for both.
        script = """
import { buildFixedArgv } from './reddit-opportunity-radar-plugin/adapter/commands.mjs';
const result = buildFixedArgv(
  {kind: 'run-analysis', batchId: 'batch-001', limit: 10, requireRealData: true},
  {pluginRoot: '/plugin', inputRoot: '/inputs', outputRoot: '/outputs', pythonExecutable: '/runtime/python'}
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
                "-B",
                "-m",
                "src.reddit_radar.cli",
                "run-mvp",
                "--input",
                "/inputs/batches/batch-001/collection/candidates.csv",
                "--batch-id",
                "batch-001",
                "--output-dir",
                "/outputs/batches/batch-001/run",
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

    def test_review_validation_and_acceptance_argv_are_fixed_and_inspect_history_never_reaches_buildFixedArgv(self) -> None:
        # inspect-history needs no Python subprocess -- it only reads files
        # already materialized under inputBindings.history, so
        # bin/radar-adapter.mjs dispatches it to run-inspect-history.mjs and
        # never calls buildFixedArgv for it (see test_real_inspect_history_*
        # for the real end-to-end behavior). buildFixedArgv itself was never
        # taught this kind's argv shape -- there isn't one -- so calling it
        # directly with kind:'inspect-history' falls through to the same
        # generic RADAR_COMMAND_FORBIDDEN every other unsupported kind gets,
        # not a special "still blocked" code.
        script = """
import { buildFixedArgv } from './reddit-opportunity-radar-plugin/adapter/commands.mjs';
const context = {pluginRoot: '/plugin', inputRoot: '/inputs', outputRoot: '/outputs', pythonExecutable: '/runtime/python'};
const review = buildFixedArgv({kind: 'validate-review', batchId: 'batch-001', expectedRunDigest: 'a'.repeat(64)}, context);
const validation = buildFixedArgv({kind: 'prepare-validation', batchId: 'batch-001', expectedReviewDigest: 'b'.repeat(64)}, context);
const acceptance = buildFixedArgv({kind: 'run-acceptance', batchId: 'batch-001', expectedValidationDigest: 'c'.repeat(64)}, context);
let blocked;
try { buildFixedArgv({kind: 'inspect-history', batchId: 'batch-001'}, context); }
catch (error) { blocked = error.code; }
process.stdout.write(JSON.stringify({review: review.argv, validation: validation.argv, acceptance: acceptance.argv, blocked}));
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
                "-B",
                "-m",
                "src.reddit_radar.cli",
                "review-decisions-validate",
                "--cards",
                "/inputs/batches/batch-001/run/opportunity_cards.json",
                "--decisions",
                "/inputs/batches/batch-001/inputs/review/decisions.json",
                "--observations",
                "/inputs/batches/batch-001/inputs/review/observations.json",
                "--output-dir",
                "/outputs/batches/batch-001/review",
            ],
        )
        self.assertEqual(
            result["validation"],
            [
                "-B",
                "-m",
                "src.reddit_radar.cli",
                "prepare-validation",
                "--cards",
                "/inputs/batches/batch-001/run/opportunity_cards.json",
                "--decisions",
                "/inputs/batches/batch-001/review/review-decisions.json",
                "--review-summary",
                "/inputs/batches/batch-001/review/review-summary.json",
                "--output-dir",
                "/outputs/batches/batch-001/validation",
            ],
        )
        self.assertEqual(
            result["acceptance"],
            [
                "-B",
                "-m",
                "src.reddit_radar.cli",
                "mvp-accept",
                "--collection-dir",
                "/inputs/batches/batch-001/collection",
                "--run-dir",
                "/inputs/batches/batch-001/run",
                "--review-dir",
                "/inputs/batches/batch-001/review",
                "--validation-dir",
                "/inputs/batches/batch-001/validation",
                "--code-root",
                "/plugin/tool",
                "--output",
                "/outputs/batches/batch-001/acceptance/mvp-acceptance.json",
            ],
        )
        self.assertEqual(result["blocked"], "RADAR_COMMAND_FORBIDDEN")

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
        # Matches the real host's artifact ref shape (Obsidian repo,
        # history-projection.mjs's normalizeArtifact): {artifactId,
        # bindingId, relativePath, digest (bare hex), size, format, mime}.
        # This was previously a Radar-invented {relativePath, sha256 (with
        # prefix), size, mime, schemaVersion} shape that never matched host
        # reality.
        binding_id = "binding_" + "a" * 24
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "manifest.json"
            artifact.write_text('{"schemaVersion":"radar.manifest/v1"}\n', encoding="utf-8")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            script = f"""
import {{ validateArtifacts }} from './reddit-opportunity-radar-plugin/adapter/artifacts.mjs';
const root = {json.dumps(str(root))};
const good = {{artifactId: 'manifest', bindingId: {json.dumps(binding_id)}, relativePath: 'manifest.json', digest: {json.dumps(digest)}, size: 38, mime: 'application/json'}};
for (const item of [good, {{...good, digest: '0'.repeat(64)}}, {{...good, relativePath: '../manifest.json'}}]) {{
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
try {{ validateArtifacts({json.dumps(str(root))}, [{{artifactId: 'manifest', bindingId: {json.dumps(binding_id)}, relativePath: 'linked.json', digest: {json.dumps(digest)}, size: 38, mime: 'application/json'}}]); process.stdout.write('ok'); }}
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
const command = buildFixedArgv({kind: 'run-analysis', batchId: 'batch-001', limit: 10, requireRealData: true}, {pluginRoot: '/plugin', inputRoot: '/inputs', outputRoot: '/outputs', pythonExecutable: '/runtime/python'});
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
        # Propagates to every descendant subprocess (unlike a per-invocation
        # -B flag), including ones run-acceptance's mvp-accept spawns
        # internally that do not each pass -B themselves.
        self.assertEqual(captured["options"]["env"]["PYTHONDONTWRITEBYTECODE"], "1")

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
        # Bare hex, no "sha256:" prefix -- must byte-match the real host's
        # own resultDigest(event.result) recomputation (Obsidian repo,
        # runtime-port.mjs / manifest.mjs's stableDigest), which never adds
        # this prefix.
        self.assertRegex(result["digest"], r"^[0-9a-f]{64}$")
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
        binding_id = "binding_" + "b" * 24
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # artifact.relativePath is relative to the full outputRoot (root
            # here), matching the real "batches/<id>/run/<file>" convention --
            # not a bare filename directly under root.
            stage_dir = root / "batches" / "batch-001" / "run"
            stage_dir.mkdir(parents=True)
            artifact = stage_dir / "manifest.json"
            content = '{"schemaVersion":"radar.manifest/v1"}\n'
            artifact.write_text(content, encoding="utf-8")
            digest = hashlib.sha256(content.encode()).hexdigest()
            script = f"""
import {{ validateStagePublication }} from './reddit-opportunity-radar-plugin/adapter/publication.mjs';
const root = {json.dumps(str(root))};
const receipt = {{batch_id: 'batch-001', config: {{real_data_acceptance: true}}, output_gate: {{passed: true}}, counts: {{card_count: 5}}, files: ['manifest.json']}};
// receipt.files stays bare (the real domain CLI's own convention);
// artifact.relativePath is relative to the full outputRoot instead, so the
// stagePrefix passed to validateStagePublication must reconcile the two.
const stagePrefix = 'batches/batch-001/run';
const artifact = {{artifactId: 'manifest', bindingId: {json.dumps(binding_id)}, relativePath: `${{stagePrefix}}/manifest.json`, digest: {json.dumps(digest)}, size: 38, mime: 'application/json'}};
const outputs = [];
try {{ validateStagePublication({{stage: 'analysis', batchId: 'batch-001', receipt, artifactRoot: root, stagePrefix, artifacts: [artifact]}}); outputs.push('ok'); }} catch (error) {{ outputs.push(error.code); }}
try {{ validateStagePublication({{stage: 'analysis', batchId: 'batch-001', receipt, artifactRoot: root, stagePrefix, artifacts: [{{...artifact, digest: '0'.repeat(64)}}]}}); outputs.push('unexpected'); }} catch (error) {{ outputs.push(error.code); }}
try {{ validateStagePublication({{stage: 'analysis', batchId: 'batch-001', receipt: {{...receipt, output_gate: {{passed: false}}}}, artifactRoot: root, stagePrefix, artifacts: [artifact]}}); outputs.push('unexpected'); }} catch (error) {{ outputs.push(error.code); }}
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
