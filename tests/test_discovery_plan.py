from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from src.reddit_radar.discovery_plan import (
    DiscoveryPlanError,
    SEED_SCHEMA_VERSION,
    build_discovery_plan,
    build_discovery_plan_from_seed,
    write_discovery_plan,
)


ROOT = Path(__file__).resolve().parents[1]


def _sources() -> dict:
    return {
        "subreddits": [
            {"name": "bookkeeping", "priority": "high"},
            {"name": "freelance", "priority": "high"},
        ],
        "queries": [
            "site:reddit.com/r/bookkeeping client documents reminder",
            "manual workflow spreadsheet",
        ],
        "exclude_patterns": ["meme", "self promotion"],
        "manual_links": [
            "https://reddit.com/r/bookkeeping/comments/abc123/document_chasing/"
        ],
    }


class DiscoveryPlanTest(unittest.TestCase):
    def _seed(self) -> dict:
        queries = [
            ("ev comparison tool", "electricvehicles"),
            ("electric car cost calculator", "electricvehicles"),
            ("ev total cost of ownership", "electricvehicles"),
            ("ev charging cost calculator", "electriccars"),
            ("used ev battery health", "electricvehicles"),
        ]
        return {
            "schema_version": SEED_SCHEMA_VERSION,
            "topic": "EV buyer decision",
            "country": "US",
            "locale": "en-US",
            "channels": ["public-web-search", "manual-import"],
            "exclude_patterns": [],
            "queries": [
                {
                    "query": query,
                    "subreddit": subreddit,
                    "channel": "public-web-search",
                    "country": "US",
                    "locale": "en-US",
                    "sort": "relevance",
                    "timeframe": "year",
                    "limit": 10,
                    "authorization": "public_no_token",
                }
                for query, subreddit in queries
            ],
        }

    def test_batch_local_seed_compiles_exact_five_public_query_specs(self) -> None:
        plan = build_discovery_plan_from_seed(self._seed(), batch_id="mvp-ev-seed-01")
        self.assertEqual(len(plan["query_specs"]), 5)
        self.assertEqual(plan["subreddits"], ["electricvehicles", "electriccars"])
        self.assertEqual(plan["channels"], ["manual-import", "public-web-search-receipt"])
        self.assertEqual(
            [item["query"] for item in plan["query_specs"]],
            [
                "ev comparison tool",
                "electric car cost calculator",
                "ev total cost of ownership",
                "ev charging cost calculator",
                "used ev battery health",
            ],
        )
        self.assertTrue(all(item["query_id"].startswith("q_") for item in plan["query_specs"]))
        self.assertEqual(plan["exclude_patterns"], [])

    def test_batch_local_seed_rejects_untyped_channel_query_and_limit(self) -> None:
        for field, value in (("channel", "reddit-oauth-search"), ("authorization", "token")):
            seed = self._seed()
            seed["queries"][0][field] = value
            with self.subTest(field=field), self.assertRaises(DiscoveryPlanError):
                build_discovery_plan_from_seed(seed, batch_id="mvp-ev-seed-01")
        seed = self._seed()
        seed["queries"][0]["limit"] = 0
        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan_from_seed(seed, batch_id="mvp-ev-seed-01")

    def test_batch_local_seed_query_ids_are_stable_and_reject_duplicates(self) -> None:
        first = build_discovery_plan_from_seed(self._seed(), batch_id="mvp-ev-seed-01")
        second = build_discovery_plan_from_seed(self._seed(), batch_id="mvp-ev-seed-02")
        self.assertEqual(
            [item["query_id"] for item in first["query_specs"]],
            [item["query_id"] for item in second["query_specs"]],
        )
        seed = self._seed()
        seed["queries"].append(dict(seed["queries"][0]))
        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan_from_seed(seed, batch_id="mvp-ev-seed-01")

    def test_batch_local_seed_rejects_non_string_country_without_traceback(self) -> None:
        for value in (123, {"country": "US"}, None):
            with self.subTest(value=value):
                seed = self._seed()
                seed["country"] = value
                with self.assertRaises(DiscoveryPlanError):
                    build_discovery_plan_from_seed(seed, batch_id="mvp-ev-seed-01")

    def test_cli_seed_rejects_duplicate_keys_and_bad_country_without_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            valid = self._seed()
            valid_json = json.dumps(valid, ensure_ascii=False, indent=2)
            duplicate_cases = {
                "top-level": valid_json.replace(
                    '  "topic": "EV buyer decision",',
                    '  "topic": "EV buyer decision",\n  "topic": "duplicate",',
                    1,
                ),
                "query-item": valid_json.replace(
                    '      "query": "ev comparison tool",',
                    '      "query": "ev comparison tool",\n      "query": "duplicate",',
                    1,
                ),
                "nested": valid_json.replace(
                    '      "country": "US",',
                    '      "country": "US",\n      "country": "duplicate",',
                    1,
                ),
            }
            for name, raw in duplicate_cases.items():
                with self.subTest(name=name):
                    seed_path = root / f"{name}.json"
                    seed_path.write_text(raw, encoding="utf-8")
                    output = root / f"output-{name}"
                    completed = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "src.reddit_radar.cli",
                            "discover",
                            "plan",
                            "--seed-plan",
                            str(seed_path),
                            "--batch-id",
                            "mvp-ev-seed-duplicate",
                            "--output-dir",
                            str(output),
                        ],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(completed.returncode, 0)
                    self.assertNotIn("Traceback", completed.stderr)
                    self.assertFalse(output.exists())

            for name, value in (("number", 123), ("object", {"country": "US"}), ("null", None)):
                with self.subTest(country=name):
                    seed = self._seed()
                    seed["country"] = value
                    seed_path = root / f"country-{name}.json"
                    seed_path.write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8")
                    output = root / f"country-output-{name}"
                    completed = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "src.reddit_radar.cli",
                            "discover",
                            "plan",
                            "--seed-plan",
                            str(seed_path),
                            "--batch-id",
                            "mvp-ev-seed-country",
                            "--output-dir",
                            str(output),
                        ],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(completed.returncode, 0)
                    self.assertNotIn("Traceback", completed.stderr)
                    self.assertFalse(output.exists())

    def test_cli_seed_output_path_absolute_and_symlink_boundaries_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            seed_path = root / "seed.json"
            seed_path.write_text(json.dumps(self._seed()), encoding="utf-8")
            absolute_output = root / "absolute-plan"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "discover",
                    "plan",
                    "--seed-plan",
                    str(seed_path),
                    "--batch-id",
                    "mvp-ev-seed-absolute",
                    "--output-dir",
                    str(absolute_output),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue((absolute_output / "plan.json").is_file())

            real = root / "real"
            (real / "child").mkdir(parents=True)
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            symlink_output = link / "child" / "plan"
            failed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "discover",
                    "plan",
                    "--seed-plan",
                    str(seed_path),
                    "--batch-id",
                    "mvp-ev-seed-symlink",
                    "--output-dir",
                    str(symlink_output),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertNotIn("Traceback", failed.stderr)
            self.assertFalse((real / "child" / "plan").exists())

    def test_fixed_queries_use_targeted_and_unscoped_subreddit_strategy(self) -> None:
        plan = build_discovery_plan(
            _sources(),
            batch_id="batch-plan-01",
            channels=["reddit-oauth-search"],
        )

        specs = plan["query_specs"]
        self.assertEqual(len(specs), 3)
        self.assertEqual(
            [(item["query"], item["subreddit"]) for item in specs],
            [
                (
                    "site:reddit.com/r/bookkeeping client documents reminder",
                    "bookkeeping",
                ),
                ("manual workflow spreadsheet", "bookkeeping"),
                ("manual workflow spreadsheet", "freelance"),
            ],
        )
        self.assertTrue(all(item["channel"] == "reddit-oauth-search" for item in specs))
        self.assertTrue(all(item["query_id"].startswith("q_") for item in specs))
        self.assertEqual(plan["exclude_patterns"], ["meme", "self promotion"])

    def test_manual_links_are_explicit_plan_entries_with_provenance(self) -> None:
        plan = build_discovery_plan(
            _sources(),
            batch_id="batch-plan-01",
            channels=["manual-import"],
        )

        self.assertEqual(plan["query_specs"], [])
        self.assertEqual(len(plan["manual_links"]), 1)
        link = plan["manual_links"][0]
        self.assertEqual(link["channel"], "manual-import")
        self.assertEqual(link["url"], "https://www.reddit.com/r/bookkeeping/comments/abc123/document_chasing")
        self.assertEqual(link["subreddit"], "bookkeeping")
        self.assertTrue(link["query_id"].startswith("q_"))

    def test_plan_and_query_ids_are_deterministic_and_channels_are_canonicalized(self) -> None:
        first = build_discovery_plan(
            _sources(),
            batch_id="batch-plan-01",
            channels=["manual-import", "reddit-oauth-search"],
            country="US",
            locale="en-US",
        )
        second = build_discovery_plan(
            _sources(),
            batch_id="batch-plan-01",
            channels=["reddit-oauth-search", "manual-import"],
            country="US",
            locale="en-US",
        )

        self.assertEqual(first["source_config_digest"], second["source_config_digest"])
        self.assertEqual(
            [item["query_id"] for item in first["query_specs"]],
            [item["query_id"] for item in second["query_specs"]],
        )
        self.assertIsNotNone(datetime.fromisoformat(first["generated_at"]).tzinfo)
        self.assertIsNotNone(datetime.fromisoformat(second["generated_at"]).tzinfo)
        self.assertRegex(first["plan_digest"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(
            [item["channel"] for item in first["query_specs"]],
            ["reddit-oauth-search"] * 3,
        )
        self.assertEqual(first["channels"], ["manual-import", "reddit-oauth-search"])

    def test_configured_channels_reject_unknown_or_disabled_channels(self) -> None:
        sources = _sources() | {"channels": ["manual-import"]}

        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan(sources, batch_id="batch-plan-01", channels=["unknown"])
        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan(
                sources,
                batch_id="batch-plan-01",
                channels=["reddit-oauth-search"],
            )

    def test_invalid_duplicate_empty_and_path_inputs_fail_closed(self) -> None:
        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan(
                _sources() | {"queries": ["same", "same"]},
                batch_id="batch-plan-01",
                channels=["reddit-oauth-search"],
            )
        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan(
                _sources() | {"manual_links": []},
                batch_id="batch-plan-01",
                channels=[],
            )
        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan(_sources(), batch_id="../escape", channels=["manual-import"])
        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan(
                _sources() | {"subreddits": [{"name": "bookkeeping", "unexpected": True}]},
                batch_id="batch-plan-01",
                channels=["reddit-oauth-search"],
            )
        with self.assertRaises(DiscoveryPlanError):
            build_discovery_plan(
                _sources(), batch_id="batch-plan-01", channels=["manual-import"], country="U S"
            )
        for field in ("sort", "timeframe"):
            with self.subTest(field=field), self.assertRaises(DiscoveryPlanError):
                build_discovery_plan(
                    _sources()
                    | {"queries": [{"query": "manual", field: ""}]},
                    batch_id="batch-plan-01",
                    channels=["reddit-oauth-search"],
                )

    def test_oauth_query_contract_rejects_invalid_enum_and_limit_at_plan_boundary(self) -> None:
        for field, value in (("sort", "unsupported"), ("timeframe", "quarter")):
            with self.subTest(field=field), self.assertRaises(DiscoveryPlanError):
                build_discovery_plan(
                    _sources()
                    | {"queries": [{"query": "client documents", field: value}]},
                    batch_id="batch-plan-01",
                    channels=["reddit-oauth-search"],
                )
        for limit in (0, 26, 100):
            with self.subTest(limit=limit), self.assertRaises(DiscoveryPlanError):
                build_discovery_plan(
                    _sources()
                    | {"queries": [{"query": "client documents", "limit": limit}]},
                    batch_id="batch-plan-01",
                    channels=["reddit-oauth-search"],
                )
        for field in ("title", "original_query", "discovery_method", "source"):
            with self.subTest(field=field), self.assertRaises(DiscoveryPlanError):
                build_discovery_plan(
                    _sources()
                    | {
                        "manual_links": [
                            {
                                "url": "https://www.reddit.com/r/bookkeeping/comments/abc123/example/",
                                field: [],
                            }
                        ]
                    },
                    batch_id="batch-plan-01",
                    channels=["manual-import"],
                )

    def test_write_publishes_plan_and_manifest_with_recomputable_digests(self) -> None:
        plan = build_discovery_plan(
            _sources(), batch_id="batch-plan-01", channels=["manual-import"]
        )
        with tempfile.TemporaryDirectory() as temporary:
            output_dir = Path(temporary) / "plan"
            manifest = write_discovery_plan(plan, output_dir)

            self.assertEqual({path.name for path in output_dir.iterdir()}, {"plan.json", "manifest.json"})
            written_plan = json.loads((output_dir / "plan.json").read_text(encoding="utf-8"))
            written_manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(written_plan, plan)
            self.assertEqual(manifest, written_manifest)
            self.assertEqual(
                written_manifest["artifacts"]["plan.json"]["sha256"],
                f"sha256:{hashlib.sha256((output_dir / 'plan.json').read_bytes()).hexdigest()}",
            )
            manifest_for_digest = dict(written_manifest)
            manifest_for_digest.pop("manifest_digest")
            canonical = json.dumps(
                manifest_for_digest,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            self.assertEqual(
                written_manifest["manifest_digest"],
                f"sha256:{hashlib.sha256(canonical).hexdigest()}",
            )
            self.assertNotIn("input_artifacts", written_manifest)
            self.assertEqual(
                written_manifest["source_config_digest"], plan["source_config_digest"]
            )
            self.assertIn("source_config_digest_basis", written_manifest)
            for field in ("generated_at", "started_at", "finished_at"):
                self.assertIsNotNone(datetime.fromisoformat(written_manifest[field]).tzinfo)

    def test_existing_output_is_a_duplicate_batch_and_leaves_no_replacement(self) -> None:
        plan = build_discovery_plan(
            _sources(), batch_id="batch-plan-01", channels=["manual-import"]
        )
        with tempfile.TemporaryDirectory() as temporary:
            output_dir = Path(temporary) / "plan"
            write_discovery_plan(plan, output_dir)
            original = (output_dir / "plan.json").read_bytes()
            with self.assertRaises(DiscoveryPlanError):
                write_discovery_plan(plan, output_dir)
            self.assertEqual((output_dir / "plan.json").read_bytes(), original)

    def test_publish_race_never_replaces_competitor_target(self) -> None:
        plan = build_discovery_plan(
            _sources(), batch_id="batch-plan-race", channels=["manual-import"]
        )
        import src.reddit_radar.discovery_plan as discovery_plan_module

        for competitor_kind in ("empty-directory", "file", "non-empty-directory"):
            with self.subTest(competitor_kind=competitor_kind), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                output_dir = root / "race-output"
                original_rename = discovery_plan_module._rename_directory_noreplace

                def create_competitor(staging: Path, target: Path) -> None:
                    if competitor_kind == "file":
                        target.write_text("competitor-file", encoding="utf-8")
                    else:
                        target.mkdir()
                        if competitor_kind == "non-empty-directory":
                            (target / "competitor.txt").write_text("competitor", encoding="utf-8")
                    original_rename(staging, target)

                with patch.object(
                    discovery_plan_module,
                    "_rename_directory_noreplace",
                    side_effect=create_competitor,
                ):
                    with self.assertRaises(DiscoveryPlanError):
                        write_discovery_plan(plan, output_dir)

                self.assertTrue(output_dir.exists())
                if competitor_kind == "file":
                    self.assertEqual(output_dir.read_text(encoding="utf-8"), "competitor-file")
                elif competitor_kind == "non-empty-directory":
                    self.assertEqual(
                        (output_dir / "competitor.txt").read_text(encoding="utf-8"),
                        "competitor",
                    )
                else:
                    self.assertEqual(list(output_dir.iterdir()), [])
                self.assertFalse((output_dir / "plan.json").exists())

    def test_output_path_traversal_and_symlink_parent_fail_closed(self) -> None:
        plan = build_discovery_plan(
            _sources(), batch_id="batch-plan-01", channels=["manual-import"]
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(DiscoveryPlanError):
                write_discovery_plan(plan, root / ".." / "escape")

            real_parent = root / "real-parent"
            real_parent.mkdir()
            linked_parent = root / "linked-parent"
            try:
                linked_parent.symlink_to(real_parent, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlink is unavailable in this test environment")
            with self.assertRaises(DiscoveryPlanError):
                write_discovery_plan(plan, linked_parent / "plan")

            real_child = root / "real" / "child"
            real_child.mkdir(parents=True)
            nested_link = root / "link"
            nested_link.symlink_to(root / "real", target_is_directory=True)
            with self.assertRaises(DiscoveryPlanError):
                write_discovery_plan(plan, nested_link / "child" / "plan")
            self.assertFalse((real_child / "plan").exists())

    def test_cli_happy_and_failure_paths_are_network_free(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources_path = root / "sources.json"
            output_dir = root / "discovery-plan"
            sources_path.write_text(json.dumps(_sources()), encoding="utf-8")
            command = [
                sys.executable,
                "-m",
                "src.reddit_radar.cli",
                "discover",
                "plan",
                "--sources",
                str(sources_path),
                "--batch-id",
                "batch-cli-01",
                "--channels",
                "manual-import",
                "--output-dir",
                str(output_dir),
            ]
            completed = subprocess.run(
                command,
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
                env={"PATH": str(Path(sys.executable).parent)},
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("Published discovery plan", completed.stdout)
            self.assertTrue((output_dir / "manifest.json").exists())

            failed = subprocess.run(
                command[:-3] + ["unknown", "--output-dir", str(root / "failed")],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("unknown channel", failed.stderr)

    def test_cli_compiles_batch_local_seed_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            seed_path = root / "ev-seed.json"
            output_dir = root / "plan"
            seed_path.write_text(json.dumps(self._seed()), encoding="utf-8")
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "discover",
                    "plan",
                    "--seed-plan",
                    str(seed_path),
                    "--batch-id",
                    "mvp-ev-seed-cli-01",
                    "--output-dir",
                    str(output_dir),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            plan = json.loads((output_dir / "plan.json").read_text(encoding="utf-8"))
            manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(plan["query_specs"]), 5)
            self.assertRegex(manifest["manifest_digest"], r"^sha256:[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
