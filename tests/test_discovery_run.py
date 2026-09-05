from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.reddit_radar.discovery_plan import (
    MANIFEST_SCHEMA_VERSION,
    SCHEMA_VERSION,
    _bytes_digest,
    _digest,
    _query_id,
    build_discovery_plan,
    write_discovery_plan,
)
from src.reddit_radar.discovery_oauth import RedditOAuthDiscoveryAdapter
from src.reddit_radar.discovery_run import DiscoveryRunError, run_discovery


ROOT = Path(__file__).resolve().parents[1]


def _sources(*, manual_links: list[dict] | None = None) -> dict:
    return {
        "subreddits": [{"name": "bookkeeping"}],
        "queries": [],
        "exclude_patterns": ["self promotion"],
        "manual_links": manual_links or [],
    }


def _publish_plan(
    root: Path,
    *,
    channels: list[str],
    manual_links: list[dict] | None = None,
    directory: str = "plan",
    queries: list[str] | None = None,
) -> Path:
    plan_dir = root / directory
    plan = build_discovery_plan(
        _sources(manual_links=manual_links) | {"queries": queries or []},
        batch_id="batch-run-01",
        channels=channels,
    )
    write_discovery_plan(plan, plan_dir)
    return plan_dir


def _row(index: int, *, url: str | None = None, title: str | None = None, text: str = "Recurring client document reminder") -> dict[str, str]:
    return {
        "title": title or f"Candidate {index}",
        "url": url or f"https://reddit.com/r/bookkeeping/comments/{index:03d}/documents/",
        "subreddit": "bookkeeping",
        "text": text,
        "source": "manual-csv",
        "channel": "manual-import",
        "original_query": "client documents reminder",
        "discovery_method": "manual-import",
        "batch_id": "batch-run-01",
        "collected_at": "2026-08-31T12:00:00+00:00",
        "review_status": "pending",
        "access_status": "unknown",
        "score": "",
        "comments": "",
        "created_at": "",
    }


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _resign_bundle(
    plan_dir: Path,
    *,
    mutate_plan=None,
    mutate_manifest=None,
) -> None:
    plan_path = plan_dir / "plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if mutate_plan is not None:
        mutate_plan(plan)
    plan["plan_digest"] = _digest(
        {key: value for key, value in plan.items() if key != "plan_digest"}
    )
    plan_bytes = (
        json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    plan_path.write_bytes(plan_bytes)

    manifest_path = plan_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["plan_digest"] = plan["plan_digest"]
    descriptor = {
        "path": "plan.json",
        "mime": "application/json",
        "size": len(plan_bytes),
        "sha256": _bytes_digest(plan_bytes),
    }
    manifest["artifacts"]["plan.json"] = descriptor
    manifest["output_artifacts"]["plan.json"] = descriptor
    if mutate_manifest is not None:
        mutate_manifest(manifest)
    manifest["manifest_digest"] = _digest(
        {key: value for key, value in manifest.items() if key != "manifest_digest"}
    )
    _write_json(manifest_path, manifest)


class DiscoveryRunTest(unittest.TestCase):
    def test_manual_csv_publishes_waiting_page_review_with_dedupe_exclude_and_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "manual.csv"
            _write_csv(
                input_path,
                [
                    _row(1, url="https://old.reddit.com/r/bookkeeping/comments/abc/documents/?sort=top"),
                    _row(2, url="https://www.reddit.com/r/bookkeeping/comments/abc/documents/"),
                    _row(3, title="Self promotion", text="This is a self promotion offer"),
                ],
            )

            result = run_discovery(plan_dir, root / "run", manual_input=input_path)

            self.assertEqual(result.stage_manifest["state"], "waiting_for_page_review")
            self.assertEqual(result.stage_manifest["counts"]["input_count"], 3)
            self.assertEqual(result.stage_manifest["counts"]["candidate_count"], 1)
            self.assertEqual(result.stage_manifest["counts"]["duplicate_count"], 1)
            self.assertEqual(result.stage_manifest["counts"]["excluded_count"], 1)
            self.assertEqual(
                {path.name for path in (root / "run").iterdir()},
                {
                    "raw-discovery.jsonl",
                    "candidates.json",
                    "page-review-template.json",
                    "stage-manifest.json",
                },
            )
            candidates = json.loads((root / "run" / "candidates.json").read_text())
            self.assertEqual(len(candidates), 1)
            self.assertTrue(candidates[0]["provenance_complete"])
            self.assertEqual(candidates[0]["batch_id"], "batch-run-01")
            self.assertEqual(candidates[0]["channel"], "manual-import")
            self.assertTrue(candidates[0]["query_id"])
            self.assertEqual(len(candidates[0]["discovery_refs"]), 2)
            raw_lines = (root / "run" / "raw-discovery.jsonl").read_text().splitlines()
            self.assertEqual(len(raw_lines), 3)
            raw_records = [json.loads(line) for line in raw_lines]
            self.assertTrue(all(record["batch_id"] == "batch-run-01" for record in raw_records))
            self.assertEqual(
                next(record for record in raw_records if record["status"] == "excluded")["reason"],
                "exclude_pattern:self promotion",
            )

    def test_excluded_duplicate_cannot_become_the_primary_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "manual.json"
            url = "https://www.reddit.com/r/bookkeeping/comments/bridge/documents"
            input_path.write_text(
                json.dumps(
                    [
                        _row(1, url=url, title="Self promotion", text="self promotion"),
                        _row(2, url=url, title="Recurring document follow-up"),
                    ]
                ),
                encoding="utf-8",
            )

            result = run_discovery(plan_dir, root / "run", manual_input=input_path)

            self.assertEqual(result.stage_manifest["counts"]["accepted_count"], 1)
            self.assertEqual(result.stage_manifest["counts"]["excluded_count"], 1)
            self.assertEqual(result.stage_manifest["counts"]["duplicate_count"], 0)
            candidate = json.loads((root / "run" / "candidates.json").read_text())[0]
            self.assertEqual(candidate["title"], "Recurring document follow-up")

    def test_json_and_plan_manual_link_keep_both_discovery_refs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            url = "https://www.reddit.com/r/bookkeeping/comments/abc/documents"
            plan_dir = _publish_plan(
                root,
                channels=["manual-import"],
                manual_links=[
                    {
                        "url": url,
                        "title": "Client documents arrive late",
                        "original_query": "client documents reminder",
                        "source": "plan-manual-link",
                    }
                ],
            )
            input_path = root / "manual.json"
            input_path.write_text(json.dumps([_row(1, url=url)]), encoding="utf-8")

            run_discovery(plan_dir, root / "run", manual_input=input_path)
            candidates = json.loads((root / "run" / "candidates.json").read_text())
            self.assertEqual(len(candidates), 1)
            self.assertEqual(
                {item["origin"] for item in candidates[0]["discovery_refs"]},
                {"plan.manual_link", "manual_input"},
            )

    def test_manual_only_without_input_waits_for_manual_input(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"], directory="plan-2")

            result = run_discovery(plan_dir, root / "run")

            self.assertEqual(result.stage_manifest["state"], "waiting_for_manual_input")
            self.assertEqual(result.stage_manifest["waiting_for"], "manual_input")
            self.assertEqual(result.stage_manifest["counts"]["candidate_count"], 0)
            self.assertTrue((root / "run" / "raw-discovery.jsonl").exists())
            self.assertTrue((root / "run" / "candidates.json").exists())

    def test_plan_manual_link_without_title_waits_without_fabricating_candidate_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["manual-import"],
                manual_links=[
                    {
                        "url": "https://www.reddit.com/r/bookkeeping/comments/abc/documents",
                    }
                ],
            )

            result = run_discovery(plan_dir, root / "run")

            self.assertEqual(result.stage_manifest["state"], "waiting_for_manual_input")
            self.assertEqual(result.stage_manifest["counts"]["invalid_count"], 1)
            self.assertEqual(json.loads((root / "run" / "candidates.json").read_text()), [])
            raw = json.loads((root / "run" / "raw-discovery.jsonl").read_text())
            self.assertEqual(raw["status"], "invalid")
            self.assertIn("missing title", raw["reason"])

    def test_plan_without_manual_channel_is_explicitly_waiting_for_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["public-web-search-receipt"],
                queries=["client documents"],
            )

            result = run_discovery(plan_dir, root / "run")

            self.assertEqual(result.stage_manifest["state"], "waiting_for_source_receipt")
            self.assertEqual(result.stage_manifest["channels"][0]["status"], "pending")
            self.assertEqual(result.stage_manifest["channels"][0]["channel"], "public-web-search-receipt")

    def test_pending_channel_prevents_mixed_run_from_appearing_complete(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["manual-import", "public-web-search-receipt"],
                manual_links=[
                    {
                        "url": "https://www.reddit.com/r/bookkeeping/comments/mixed/documents",
                        "title": "Recurring document follow-up",
                    }
                ],
            )

            result = run_discovery(plan_dir, root / "run")

            self.assertEqual(result.stage_manifest["state"], "waiting_for_source_receipt")
            self.assertEqual(result.stage_manifest["pending_channels"], ["public-web-search-receipt"])
            self.assertEqual(result.stage_manifest["required_next_steps"], ["source_receipt", "page_review"])

    def test_waiting_obligations_include_valid_page_review_and_unresolved_manual_input(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "manual.json"
            valid = _row(1)
            invalid = _row(2)
            invalid["title"] = ""
            input_path.write_text(json.dumps([valid, invalid]), encoding="utf-8")

            result = run_discovery(plan_dir, root / "run", manual_input=input_path)

            self.assertEqual(result.stage_manifest["state"], "waiting_for_manual_input")
            self.assertEqual(
                result.stage_manifest["required_next_steps"],
                ["manual_input", "page_review"],
            )

    def test_mixed_without_manual_input_prioritizes_source_receipt_and_lists_manual_input(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["manual-import", "public-web-search-receipt"],
                queries=["client documents"],
                directory="mixed-plan-no-input",
            )

            result = run_discovery(plan_dir, root / "run")

            self.assertEqual(result.stage_manifest["state"], "waiting_for_source_receipt")
            self.assertEqual(
                result.stage_manifest["required_next_steps"],
                ["source_receipt", "manual_input"],
            )

    def test_mixed_with_candidate_lists_source_receipt_before_page_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["manual-import", "public-web-search-receipt"],
                queries=["client documents"],
                directory="mixed-plan-with-input",
            )
            input_path = root / "manual.json"
            input_path.write_text(json.dumps([_row(1)]), encoding="utf-8")

            result = run_discovery(plan_dir, root / "run", manual_input=input_path)

            self.assertEqual(result.stage_manifest["state"], "waiting_for_source_receipt")
            self.assertEqual(
                result.stage_manifest["required_next_steps"],
                ["source_receipt", "page_review"],
            )

    def test_plan_bundle_rejects_re_signed_malformed_stage_and_relations(self) -> None:
        scenarios = (
            ("stage", lambda plan: plan.update({"stage": "discover"})),
            ("query_specs_type", lambda plan: plan.update({"query_specs": {}})),
            ("entries_relation", lambda plan: plan.update({"entries": []})),
            ("counts_relation", lambda plan: plan["counts"].update({"entries": 99})),
            ("duplicate_query_id", lambda plan: plan["entries"].append(dict(plan["entries"][0]))),
        )
        for name, mutate in scenarios:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(
                    root,
                    channels=["reddit-oauth-search"],
                    queries=["client documents"],
                )
                _resign_bundle(plan_dir, mutate_plan=mutate)

                with self.assertRaises(DiscoveryRunError):
                    run_discovery(plan_dir, root / "run")
                self.assertFalse((root / "run").exists())

    def test_re_signed_oauth_plan_rejects_typed_contract_attacks(self) -> None:
        def mutate_entry(plan, **changes):
            entry = plan["query_specs"][0]
            entry.update(changes)
            entry["query_id"] = _query_id(entry)

        scenarios = (
            ("sort", lambda plan: mutate_entry(plan, sort="unsupported")),
            ("timeframe", lambda plan: mutate_entry(plan, timeframe="quarter")),
            ("limit", lambda plan: mutate_entry(plan, limit=100)),
            (
                "subreddit",
                lambda plan: (
                    plan["subreddits"].__setitem__(0, "bad subreddit"),
                    mutate_entry(plan, subreddit="bad subreddit"),
                ),
            ),
        )
        for name, mutate in scenarios:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(
                    root,
                    channels=["reddit-oauth-search"],
                    queries=["client documents"],
                )
                _resign_bundle(plan_dir, mutate_plan=mutate)

                with self.assertRaises(DiscoveryRunError):
                    run_discovery(plan_dir, root / "run")
                self.assertFalse((root / "run").exists())

    def test_plan_bundle_rejects_re_signed_manifest_relation_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["reddit-oauth-search"],
                queries=["client documents"],
            )
            _resign_bundle(
                plan_dir,
                mutate_manifest=lambda manifest: manifest.update(
                    {"stage": "discover", "channels": [], "counts": {}}
                ),
            )

            with self.assertRaises(DiscoveryRunError):
                run_discovery(plan_dir, root / "run")
            self.assertFalse((root / "run").exists())

    def test_manual_input_review_and_access_claims_are_reset_at_discovery_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "review-claimed.json"
            row = _row(1)
            row.update({"review_status": "reviewed", "access_status": "accessible"})
            input_path.write_text(json.dumps([row]), encoding="utf-8")

            run_discovery(plan_dir, root / "run", manual_input=input_path)
            candidate = json.loads((root / "run" / "candidates.json").read_text())[0]
            raw = json.loads((root / "run" / "raw-discovery.jsonl").read_text())
            self.assertEqual(candidate["review_status"], "pending")
            self.assertEqual(candidate["access_status"], "unknown")
            self.assertEqual(raw["review_status"], "pending")
            self.assertEqual(raw["access_status"], "unknown")

    def test_manual_query_id_is_derived_stable_and_rejects_forgery(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            first = _row(1)
            first.pop("query_id", None)
            second = _row(2)
            second.pop("query_id", None)
            second["original_query"] = "receipt collection client"
            input_path = root / "lineage.json"
            input_path.write_text(json.dumps([first, second]), encoding="utf-8")

            run_discovery(plan_dir, root / "run", manual_input=input_path)
            candidates = json.loads((root / "run" / "candidates.json").read_text())
            self.assertEqual(len({item["query_id"] for item in candidates}), 2)

            stable_path = root / "stable.json"
            stable_path.write_text(json.dumps([first]), encoding="utf-8")
            stable_result = run_discovery(plan_dir, root / "stable-run", manual_input=stable_path)
            stable_candidate = json.loads(
                (stable_result.output_dir / "candidates.json").read_text()
            )[0]
            self.assertEqual(stable_candidate["query_id"], candidates[0]["query_id"])

            forged = dict(first)
            forged["query_id"] = "q_" + "0" * 64
            forged_path = root / "forged.json"
            forged_path.write_text(json.dumps([forged]), encoding="utf-8")
            with self.assertRaises(DiscoveryRunError):
                run_discovery(plan_dir, root / "forged-run", manual_input=forged_path)
            self.assertFalse((root / "forged-run").exists())

    def test_manual_input_cannot_bypass_a_plan_without_manual_channel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["reddit-oauth-search"],
                queries=["client documents"],
            )
            input_path = root / "manual.json"
            input_path.write_text(json.dumps([_row(1)]), encoding="utf-8")

            with self.assertRaises(DiscoveryRunError):
                run_discovery(plan_dir, root / "run", manual_input=input_path)
            self.assertFalse((root / "run").exists())

    def test_plan_and_manifest_tamper_fail_before_publishing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            plan_path = plan_dir / "plan.json"
            plan = json.loads(plan_path.read_text())
            plan["batch_id"] = "tampered"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(DiscoveryRunError):
                run_discovery(plan_dir, root / "plan-tampered-run")
            self.assertFalse((root / "plan-tampered-run").exists())

            plan_dir = _publish_plan(root, channels=["manual-import"], directory="plan-2")
            manifest_path = plan_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["manifest_digest"] = "sha256:" + "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DiscoveryRunError):
                run_discovery(plan_dir, root / "manifest-tampered-run")
            self.assertFalse((root / "manifest-tampered-run").exists())

    def test_shared_publish_race_preserves_competitor_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "manual.json"
            input_path.write_text(json.dumps([_row(1)]), encoding="utf-8")
            output_dir = root / "race-run"

            import src.reddit_radar.discovery_plan as discovery_plan_module

            original_rename = discovery_plan_module._rename_directory_noreplace

            def create_competitor(staging: Path, target: Path) -> None:
                target.mkdir()
                (target / "competitor.txt").write_text("preserve", encoding="utf-8")
                original_rename(staging, target)

            with patch.object(
                discovery_plan_module,
                "_rename_directory_noreplace",
                side_effect=create_competitor,
            ):
                with self.assertRaises(DiscoveryRunError):
                    run_discovery(plan_dir, output_dir, manual_input=input_path)

            self.assertEqual(
                (output_dir / "competitor.txt").read_text(encoding="utf-8"),
                "preserve",
            )
            self.assertFalse((output_dir / "stage-manifest.json").exists())

    def test_stage_manifest_artifact_digests_are_recomputable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "manual.json"
            input_path.write_text(json.dumps([_row(1)]), encoding="utf-8")
            run_dir = root / "run"

            run_discovery(plan_dir, run_dir, manual_input=input_path)
            manifest = json.loads((run_dir / "stage-manifest.json").read_text())
            for name, artifact in manifest["artifacts"].items():
                data = (run_dir / artifact["path"]).read_bytes()
                self.assertEqual(artifact["size"], len(data))
                self.assertEqual(
                    artifact["sha256"],
                    "sha256:" + hashlib.sha256(data).hexdigest(),
                )
            input_artifact = manifest["input_artifacts"]["manual-input"]
            input_bytes = input_path.read_bytes()
            self.assertEqual(input_artifact["size"], len(input_bytes))
            self.assertEqual(
                input_artifact["sha256"],
                "sha256:" + hashlib.sha256(input_bytes).hexdigest(),
            )
            self.assertEqual(manifest["output_artifacts"], manifest["artifacts"])
            digest_input = dict(manifest)
            digest_input.pop("manifest_digest")
            canonical = json.dumps(
                digest_input, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
            self.assertEqual(
                manifest["manifest_digest"],
                "sha256:" + hashlib.sha256(canonical).hexdigest(),
            )

    def test_nested_symlink_and_existing_output_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            real = root / "real" / "child"
            real.mkdir(parents=True)
            link = root / "link"
            link.symlink_to(root / "real", target_is_directory=True)
            with self.assertRaises(DiscoveryRunError):
                run_discovery(plan_dir, link / "child" / "run")
            self.assertFalse((real / "run").exists())

            output = root / "run"
            run_discovery(plan_dir, output)
            with self.assertRaises(DiscoveryRunError):
                run_discovery(plan_dir, output)

    def test_cli_happy_and_failure_paths_are_network_free(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "manual.json"
            input_path.write_text(json.dumps([_row(1)]), encoding="utf-8")
            output = root / "run"
            command = [
                sys.executable,
                "-m",
                "src.reddit_radar.cli",
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(output),
                "--manual-input",
                str(input_path),
            ]
            completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("waiting_for_page_review", completed.stdout)
            self.assertTrue((output / "stage-manifest.json").exists())

            failed = subprocess.run(
                command[:-2] + ["--manual-input", str(root / "missing.csv")],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("discover run failed", failed.stderr)

    def test_missing_oauth_token_waits_without_calling_adapter(self) -> None:
        class FakeOAuth:
            calls = 0

            def discover(self, query_spec, bearer_token):
                self.calls += 1
                raise AssertionError("adapter must not be called without a token")

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["reddit-oauth-search"],
                queries=["site:reddit.com/r/bookkeeping client documents"],
            )
            fake = FakeOAuth()
            with patch.dict(os.environ, {}, clear=True):
                result = run_discovery(plan_dir, root / "run", oauth_adapter=fake)

            self.assertEqual(fake.calls, 0)
            self.assertEqual(result.stage_manifest["state"], "waiting_for_source_credentials")
            self.assertEqual(result.stage_manifest["waiting_for"], "source_credentials")
            self.assertEqual(result.stage_manifest["required_next_steps"], ["source_credentials"])
            receipt = result.stage_manifest["query_receipts"][0]
            self.assertEqual(receipt["status"], "waiting_for_source_credentials")
            self.assertEqual(receipt["started_count"], 0)
            self.assertEqual(receipt["sort"], "relevance")
            self.assertEqual(receipt["timeframe"], "year")
            self.assertEqual(receipt["requested_limit"], 10)
            self.assertIsNone(receipt["effective_limit"])
            self.assertEqual(receipt["authorization"], "reddit_bearer_token")
            self.assertFalse(receipt["executed"])
            self.assertNotIn("REDDIT_BEARER_TOKEN_VALUE", json.dumps(result.stage_manifest))

    def test_oauth_missing_token_cli_publishes_waiting_checkpoint_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["reddit-oauth-search"],
                queries=["site:reddit.com/r/bookkeeping client documents"],
            )
            output = root / "run"
            command = [
                sys.executable,
                "-m",
                "src.reddit_radar.cli",
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(output),
            ]
            with patch.dict(os.environ, {}, clear=True):
                completed = subprocess.run(
                    command,
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("waiting_for_source_credentials", completed.stdout)
            self.assertTrue((output / "stage-manifest.json").exists())

    def test_oauth_adapter_strips_site_prefix_and_passes_typed_query_arguments(self) -> None:
        spec = {
            "query_id": "q_" + "1" * 64,
            "channel": "reddit-oauth-search",
            "query": "site:reddit.com/r/bookkeeping client documents",
            "subreddit": "bookkeeping",
            "limit": 7,
            "sort": "top",
            "timeframe": "month",
        }
        with patch(
            "src.reddit_radar.discovery_oauth.collect_search_candidates",
            return_value=[],
        ) as collect:
            result = RedditOAuthDiscoveryAdapter().discover(spec, "token-value")

        self.assertEqual(result, [])
        collect.assert_called_once_with(
            "bookkeeping",
            "client documents",
            "token-value",
            limit=7,
            sort="top",
            timeframe="month",
        )

    def test_oauth_adapter_rejects_invalid_typed_query_spec_before_network(self) -> None:
        base = {
            "channel": "reddit-oauth-search",
            "query": "client documents",
            "subreddit": "bookkeeping",
            "limit": 10,
            "sort": "relevance",
            "timeframe": "year",
        }
        for field, value in (
            ("subreddit", "bookkeeping with spaces"),
            ("sort", "unsupported"),
            ("timeframe", "quarter"),
            ("limit", 26),
        ):
            with self.subTest(field=field), patch(
                "src.reddit_radar.discovery_oauth.collect_search_candidates"
            ) as collect:
                spec = dict(base)
                spec[field] = value
                with self.assertRaises(ValueError):
                    RedditOAuthDiscoveryAdapter().discover(spec, "token-value")
                collect.assert_not_called()

    def test_oauth_queries_run_in_plan_order_and_record_query_receipts(self) -> None:
        class FakeOAuth:
            def __init__(self):
                self.calls = []

            def discover(self, query_spec, bearer_token):
                self.calls.append(query_spec["query"])
                return [
                    {
                        "title": f"OAuth result {len(self.calls)}",
                        "url": f"https://www.reddit.com/r/bookkeeping/comments/oauth{len(self.calls)}/item",
                        "subreddit": "bookkeeping",
                        "score": 3,
                        "comments": 1,
                    }
                ]

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["reddit-oauth-search"],
                queries=[
                    "site:reddit.com/r/bookkeeping client documents",
                    "site:reddit.com/r/bookkeeping receipt reminder",
                ],
            )
            fake = FakeOAuth()
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "token-value"}, clear=True):
                result = run_discovery(plan_dir, root / "run", oauth_adapter=fake)

            self.assertEqual(
                fake.calls,
                [
                    "site:reddit.com/r/bookkeeping client documents",
                    "site:reddit.com/r/bookkeeping receipt reminder",
                ],
            )
            receipts = result.stage_manifest["query_receipts"]
            self.assertEqual([item["original_query"] for item in receipts], fake.calls)
            self.assertTrue(all(item["completed_count"] == 1 for item in receipts))
            for receipt in receipts:
                self.assertEqual(receipt["sort"], "relevance")
                self.assertEqual(receipt["timeframe"], "year")
                self.assertEqual(receipt["requested_limit"], 10)
                self.assertEqual(receipt["effective_limit"], 10)
                self.assertEqual(receipt["authorization"], "reddit_bearer_token")
                self.assertTrue(receipt["executed"])
                self.assertEqual(receipt["result_count"], 1)
                self.assertEqual(receipt["candidate_contribution_count"], 1)
                self.assertEqual(receipt["accepted_count"], 1)
            raw = [json.loads(line) for line in (root / "run" / "raw-discovery.jsonl").read_text().splitlines()]
            self.assertEqual(
                [item["source_record_id"] for item in raw],
                ["oauth-001-001", "oauth-002-001"],
            )
            self.assertEqual(result.stage_manifest["state"], "waiting_for_page_review")
            for name, descriptor in result.stage_manifest["output_artifacts"].items():
                data = (root / "run" / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor["size"], len(data))
                self.assertEqual(descriptor["sha256"], _bytes_digest(data))

    def test_oauth_empty_results_require_query_expansion(self) -> None:
        class EmptyOAuth:
            def discover(self, query_spec, bearer_token):
                return []

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["reddit-oauth-search"],
                queries=["site:reddit.com/r/bookkeeping client documents"],
            )
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "token-value"}, clear=True):
                result = run_discovery(
                    plan_dir,
                    root / "run",
                    oauth_adapter=EmptyOAuth(),
                )

            self.assertEqual(result.stage_manifest["state"], "waiting_for_expand_query_plan")
            self.assertEqual(result.stage_manifest["required_next_steps"], ["expand_query_plan"])
            self.assertEqual(result.stage_manifest["query_receipts"][0]["status"], "completed_empty")
            self.assertEqual(result.stage_manifest["query_receipts"][0]["empty_count"], 1)

    def test_oauth_results_filtered_out_require_query_expansion_not_manual_input(self) -> None:
        class FilteringOAuth:
            def discover(self, query_spec, bearer_token):
                return [
                    {
                        "title": "spam offer",
                        "url": "https://www.reddit.com/r/bookkeeping/comments/filtered/item",
                        "subreddit": "bookkeeping",
                        "score": 4,
                        "comments": 1,
                    }
                ]

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = _sources() | {
                "exclude_patterns": ["spam"],
                "queries": ["site:reddit.com/r/bookkeeping client documents"],
            }
            plan_dir = root / "plan"
            write_discovery_plan(
                build_discovery_plan(
                    sources,
                    batch_id="batch-run-01",
                    channels=["reddit-oauth-search"],
                ),
                plan_dir,
            )
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "token-value"}, clear=True):
                result = run_discovery(
                    plan_dir,
                    root / "run",
                    oauth_adapter=FilteringOAuth(),
                )

            manifest = result.stage_manifest
            self.assertEqual(manifest["state"], "waiting_for_expand_query_plan")
            self.assertEqual(manifest["waiting_for"], "expand_query_plan")
            self.assertEqual(manifest["required_next_steps"], ["expand_query_plan"])
            channel = manifest["channels"][0]
            self.assertEqual(channel["status"], "completed")
            self.assertEqual(channel["result_count"], 1)
            self.assertEqual(channel["candidate_contribution_count"], 0)
            self.assertEqual(channel["accepted_count"], 0)
            receipt = manifest["query_receipts"][0]
            self.assertEqual(receipt["result_count"], 1)
            self.assertEqual(receipt["candidate_contribution_count"], 0)
            self.assertEqual(receipt["accepted_count"], 0)
            self.assertNotIn("manual_input", manifest["required_next_steps"])
            self.assertEqual(manifest["counts"]["accepted_count"], 0)

    def test_invalid_oauth_adapter_schema_fails_closed_without_publishing(self) -> None:
        class InvalidOAuth:
            def discover(self, query_spec, bearer_token):
                return [{
                    "url": "https://www.reddit.com/r/bookkeeping/comments/bad/item",
                    "subreddit": "bookkeeping",
                }]

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["reddit-oauth-search"],
                queries=["site:reddit.com/r/bookkeeping client documents"],
            )
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "token-value"}, clear=True):
                with self.assertRaises(DiscoveryRunError):
                    run_discovery(
                        plan_dir,
                        root / "run",
                        oauth_adapter=InvalidOAuth(),
                    )
            self.assertFalse((root / "run").exists())

    def test_oauth_failure_does_not_publish_partial_output_or_secret(self) -> None:
        class FailingOAuth:
            def __init__(self):
                self.calls = 0

            def discover(self, query_spec, bearer_token):
                self.calls += 1
                if self.calls == 2:
                    raise RuntimeError("Bearer SECRET_TOKEN_VALUE")
                return []

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["reddit-oauth-search"],
                queries=["first query", "second query"],
            )
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "SECRET_TOKEN_VALUE"}, clear=True):
                with self.assertRaises(DiscoveryRunError) as error:
                    run_discovery(plan_dir, root / "run", oauth_adapter=FailingOAuth())

            self.assertNotIn("SECRET_TOKEN_VALUE", str(error.exception))
            self.assertFalse((root / "run").exists())

    def test_manual_and_oauth_duplicate_preserves_cross_channel_lineage_and_provenance(self) -> None:
        class DuplicateOAuth:
            def discover(self, query_spec, bearer_token):
                return [
                    {
                        "title": "OAuth duplicate",
                        "url": "https://www.reddit.com/r/bookkeeping/comments/shared/item?sort=top",
                        "subreddit": "bookkeeping",
                        "score": 8,
                        "comments": 2,
                        "review_status": "reviewed",
                        "access_status": "accessible",
                    }
                ]

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["manual-import", "reddit-oauth-search"],
                queries=["site:reddit.com/r/bookkeeping client documents"],
                manual_links=[
                    {
                        "url": "https://www.reddit.com/r/bookkeeping/comments/shared/item",
                        "title": "Manual duplicate",
                        "original_query": "client documents",
                    }
                ],
            )
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "token-value"}, clear=True):
                result = run_discovery(
                    plan_dir,
                    root / "run",
                    oauth_adapter=DuplicateOAuth(),
                )

            self.assertEqual(result.stage_manifest["counts"]["candidate_count"], 1)
            candidate = json.loads((root / "run" / "candidates.json").read_text())[0]
            self.assertTrue(candidate["provenance_complete"])
            self.assertEqual(candidate["review_status"], "pending")
            self.assertEqual(candidate["access_status"], "unknown")
            self.assertEqual(candidate["batch_id"], "batch-run-01")
            self.assertTrue(candidate["query_id"].startswith("q_"))
            self.assertEqual(
                {ref["channel"] for ref in candidate["discovery_refs"]},
                {"manual-import", "reddit-oauth-search"},
            )
            self.assertEqual(
                {ref["origin"] for ref in candidate["discovery_refs"]},
                {"plan.manual_link", "oauth_search"},
            )
            channel_status = {
                item["channel"]: item for item in result.stage_manifest["channels"]
            }
            self.assertEqual(channel_status["manual-import"]["result_count"], 1)
            self.assertEqual(channel_status["manual-import"]["candidate_contribution_count"], 1)
            self.assertEqual(channel_status["manual-import"]["accepted_count"], 1)
            self.assertEqual(channel_status["reddit-oauth-search"]["result_count"], 1)
            self.assertEqual(channel_status["reddit-oauth-search"]["candidate_contribution_count"], 0)
            self.assertEqual(channel_status["reddit-oauth-search"]["accepted_count"], 0)
            raw = [json.loads(line) for line in (root / "run" / "raw-discovery.jsonl").read_text().splitlines()]
            oauth_raw = next(item for item in raw if item["origin"] == "oauth_search")
            self.assertEqual(oauth_raw["adapter_query"], "client documents")
            self.assertEqual(oauth_raw["review_status"], "pending")
            self.assertEqual(oauth_raw["access_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
