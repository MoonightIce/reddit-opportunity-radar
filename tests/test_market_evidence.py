from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.discovery_plan import _bytes_digest, _digest
from src.reddit_radar.keyword_cluster import market_evidence_projection_digest
from src.reddit_radar.market_evidence import (
    MARKET_EVIDENCE_RECEIPT_SCHEMA,
    MarketEvidenceError,
    continue_market_evidence,
)

from tests import test_market_gate_rules


ROOT = Path(__file__).resolve().parents[1]


def _write_bytes(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _write_json(path: Path, value: object) -> Path:
    return _write_bytes(
        path,
        (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    )


class MarketEvidenceTest(unittest.TestCase):
    def _rules_stage(self, root: Path, *, public: bool = False) -> Path:
        helper = test_market_gate_rules.MarketGateRulesTest()
        keyword_stage = helper._keyword_stage(root / "keyword", public=public)
        rules_receipt = helper._rules_receipt(keyword_stage, root / "rules.json")
        return test_market_gate_rules.continue_market_gate_rules(
            keyword_stage, rules_receipt, root / "rules-stage"
        ).output_dir

    def _receipt_value(self, rules_stage: Path) -> dict[str, object]:
        manifest = json.loads((rules_stage / "stage-manifest.json").read_text())
        template = json.loads((rules_stage / "market-evidence-template.json").read_text())
        items = []
        for cluster in template["clusters"]:
            for keyword in cluster["exact_keywords"]:
                items.append(
                    {
                        "cluster_id": cluster["cluster_id"],
                        "exact_keyword": keyword,
                        "search_volume": {
                            "value": 100,
                            "provider": "offline-volume",
                            "country": template["country"],
                            "device": "all",
                            "observed_at": "2026-08-31T15:00:00+08:00",
                        },
                        "keyword_difficulty": {
                            "value": 45,
                            "provider": "offline-kd",
                            "country": template["country"],
                            "device": "all",
                            "observed_at": "2026-08-31T15:00:00+08:00",
                        },
                        "cpc": {
                            "value": 0.5,
                            "currency": template["rules"]["cpc_currency"],
                            "provider": "offline-cpc",
                            "country": template["country"],
                            "device": "all",
                            "observed_at": "2026-08-31T15:00:00+08:00",
                        },
                        "serp": {
                            "intent": "commercial",
                            "provider": "offline-serp",
                            "country": template["country"],
                            "locale": template["locale"],
                            "device": "all",
                            "observed_at": "2026-08-31T15:00:00+08:00",
                            "reviewer": {"actor_type": "human", "actor_id": "market-reviewer"},
                            "ads_visible": True,
                            "commercial_result_count": 2,
                            "result_summary": "The result page contains specific commercial workflow tools.",
                            "counterevidence": "Search intent can still overstate buyer urgency.",
                        },
                    }
                )
        return {
            "schema_version": MARKET_EVIDENCE_RECEIPT_SCHEMA,
            "batch_id": manifest["batch_id"],
            "plan_digest": manifest["plan_digest"],
            "prior_stage_manifest_digest": manifest["manifest_digest"],
            "rules_digest": manifest["rules_digest"],
            "author": {"actor_type": "human", "actor_id": "market-evidence-reviewer"},
            "items": items,
        }

    def _receipt(self, rules_stage: Path, destination: Path) -> Path:
        return _write_json(destination, self._receipt_value(rules_stage))

    def test_manual_happy_path_computes_gate_and_preserves_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root)
            receipt = self._receipt(rules_stage, root / "market-receipt.json")
            original = receipt.read_bytes()
            result = continue_market_evidence(rules_stage, receipt, root / "market")
            manifest = result.stage_manifest
            self.assertEqual(manifest["stage"], "market_gate")
            self.assertEqual(manifest["state"], "ready_for_acceptance")
            self.assertEqual(manifest["waiting_for"], "discovery_acceptance")
            self.assertEqual(manifest["required_next_steps"], ["discovery_acceptance"])
            self.assertEqual(manifest["market_gate"]["outcome"], "passed")
            self.assertNotIn("market_evidence_template_binding", manifest)
            self.assertIn("market-evidence-template.rules-stage.json", manifest["artifacts"])
            self.assertIn("market-evidence-receipt.json", manifest["artifacts"])
            self.assertIn("market-gate.json", manifest["artifacts"])
            self.assertFalse((result.output_dir / "market-evidence-template.json").exists())
            self.assertEqual(
                (result.output_dir / "market-evidence-receipt.json").read_bytes(), original
            )
            gate = json.loads((result.output_dir / "market-gate.json").read_text())
            self.assertEqual(gate["outcome"], "passed")
            self.assertTrue(gate["checks"])
            for name, descriptor in manifest["artifacts"].items():
                data = (result.output_dir / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor["size"], len(data), name)
                self.assertEqual(descriptor["sha256"], _bytes_digest(data), name)
            archive = result.output_dir / "market-evidence-template.rules-stage.json"
            self.assertEqual(
                archive.read_bytes(), (rules_stage / "market-evidence-template.json").read_bytes()
            )
            old = manifest["prior_stage"]["artifacts"]["market-evidence-template.rules-stage.json"]
            self.assertEqual(old, manifest["artifacts"]["market-evidence-template.rules-stage.json"])

    def test_failed_metric_is_valid_business_result(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root)
            value = self._receipt_value(rules_stage)
            value["items"][0]["search_volume"]["value"] = 99
            receipt = _write_json(root / "failed.json", value)
            result = continue_market_evidence(rules_stage, receipt, root / "failed-output")
            self.assertEqual(result.stage_manifest["market_gate"]["outcome"], "failed")
            gate = json.loads((result.output_dir / "market-gate.json").read_text())
            self.assertFalse(gate["outcome"] == "passed")
            self.assertTrue(any(not check["passed"] for check in gate["checks"]))

    def test_all_comparator_boundaries_and_stale_metrics_are_computed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root)
            value = self._receipt_value(rules_stage)
            item = value["items"][0]
            item["search_volume"]["value"] = 99
            item["keyword_difficulty"]["value"] = 46
            item["cpc"]["value"] = 0.49
            item["serp"]["intent"] = "informational"
            for section in ("search_volume", "keyword_difficulty", "cpc", "serp"):
                item[section]["observed_at"] = "2026-09-01T00:00:00+08:00"
            receipt = _write_json(root / "comparators.json", value)
            result = continue_market_evidence(
                rules_stage,
                receipt,
                root / "comparators-output",
                evaluated_at="2026-10-02T00:00:00+08:00",
            )
            checks = json.loads((result.output_dir / "market-gate.json").read_text())["checks"]
            failed_names = {check["check"] for check in checks if not check["passed"]}
            self.assertTrue(
                {
                    "search_volume_min",
                    "keyword_difficulty_max",
                    "cpc_min",
                    "serp_intent",
                    "search_volume_freshness",
                    "keyword_difficulty_freshness",
                    "cpc_freshness",
                    "serp_freshness",
                } <= failed_names
            )

    def test_exact_keyword_coverage_is_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root)
            valid = self._receipt_value(rules_stage)
            cases = {
                "missing": valid["items"][:-1],
                "extra": valid["items"] + [copy.deepcopy(valid["items"][0])],
                "duplicate": [copy.deepcopy(valid["items"][0]), copy.deepcopy(valid["items"][0])]
                + valid["items"][1:],
            }
            for name, items in cases.items():
                with self.subTest(name=name):
                    value = copy.deepcopy(valid)
                    value["items"] = items
                    receipt = _write_json(root / f"{name}.json", value)
                    with self.assertRaises(MarketEvidenceError):
                        continue_market_evidence(rules_stage, receipt, root / f"{name}-output")
                    self.assertFalse((root / f"{name}-output").exists())

    def test_metric_metadata_and_timestamps_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root)
            valid = self._receipt_value(rules_stage)
            cases = {
                "country": ("search_volume", "country", "GB"),
                "locale": ("serp", "locale", "fr-FR"),
                "device": ("cpc", "device", "tablet"),
                "future": ("serp", "observed_at", "2026-09-02T00:00:00+08:00"),
                "before-registered": ("cpc", "observed_at", "2026-08-31T13:59:59+08:00"),
                "naive": ("keyword_difficulty", "observed_at", "2026-08-31T15:00:00"),
            }
            for name, (section, field, replacement) in cases.items():
                with self.subTest(name=name):
                    value = copy.deepcopy(valid)
                    value["items"][0][section][field] = replacement
                    receipt = _write_json(root / f"{name}.json", value)
                    with self.assertRaises(MarketEvidenceError):
                        continue_market_evidence(
                            rules_stage,
                            receipt,
                            root / f"{name}-output",
                            evaluated_at="2026-09-01T00:00:00+08:00",
                        )
                    self.assertFalse((root / f"{name}-output").exists())

    def test_duplicate_nan_inf_and_self_report_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root)
            normal = self._receipt_value(rules_stage)
            normal_path = _write_json(root / "normal.json", normal)
            original = normal_path.read_text()
            duplicate = original.replace(
                '  "rules_digest": "' + normal["rules_digest"] + '",',
                '  "rules_digest": "' + normal["rules_digest"] + '",\n'
                '  "rules_digest": "sha256:' + '0' * 64 + '",',
                1,
            )
            for name, raw in {
                "duplicate": duplicate,
                "nan": original.replace('"value": 100', '"value": NaN', 1),
                "infinity": original.replace('"value": 0.5', '"value": Infinity', 1),
                "self-report": original.replace('  "items": [', '  "outcome": "passed",\n  "items": [', 1),
            }.items():
                with self.subTest(name=name):
                    path = _write_bytes(root / f"{name}.json", raw.encode())
                    output = root / f"{name}-output"
                    with self.assertRaises(MarketEvidenceError):
                        continue_market_evidence(rules_stage, path, output)
                    self.assertFalse(output.exists())

    def test_public_stage_carries_public_receipt_and_cli_is_offline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root, public=True)
            receipt = self._receipt(rules_stage, root / "market.json")
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "discover",
                    "continue",
                    "--run-dir",
                    str(rules_stage),
                    "--receipt-kind",
                    "market-evidence",
                    "--receipt",
                    str(receipt),
                    "--output-dir",
                    str(root / "cli-output"),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue((root / "cli-output" / "market-gate.json").is_file())
            self.assertTrue((root / "cli-output" / "public-web-search-receipt.json").is_file())

    def test_resigned_public_receipt_history_is_rejected(self) -> None:
        """A current descriptor/binding re-sign must not replace source history."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root, public=True)
            manifest_path = rules_stage / "stage-manifest.json"
            manifest = json.loads(manifest_path.read_text())
            public_path = rules_stage / "public-web-search-receipt.json"
            public_value = json.loads(public_path.read_text())
            public_value["provider"] = "tampered-after-review"
            public_value["queries"][0]["results"][0]["title"] = "tampered result after review"
            public_bytes = (json.dumps(public_value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
            public_path.write_bytes(public_bytes)
            public_artifact = {
                "path": "public-web-search-receipt.json",
                "mime": "application/json",
                "size": len(public_bytes),
                "sha256": _bytes_digest(public_bytes),
            }
            for field in ("artifacts", "output_artifacts", "input_artifacts"):
                if "public-web-search-receipt.json" in manifest[field]:
                    manifest[field]["public-web-search-receipt.json"] = copy.deepcopy(public_artifact)
            market = json.loads((rules_stage / "market-evidence-template.json").read_text())
            new_projection = market_evidence_projection_digest(manifest)
            market["prior_stage_projection_digest"] = new_projection
            market_bytes = (json.dumps(market, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
            (rules_stage / "market-evidence-template.json").write_bytes(market_bytes)
            market_artifact = {
                "path": "market-evidence-template.json",
                "mime": "application/json",
                "size": len(market_bytes),
                "sha256": _bytes_digest(market_bytes),
            }
            manifest["artifacts"]["market-evidence-template.json"] = market_artifact
            manifest["output_artifacts"]["market-evidence-template.json"] = copy.deepcopy(market_artifact)
            manifest["input_artifacts"]["market-evidence-template.json"] = copy.deepcopy(market_artifact)
            manifest["market_evidence_template_binding"]["sha256"] = new_projection
            manifest["manifest_digest"] = _digest(
                {key: value for key, value in manifest.items() if key != "manifest_digest"}
            )
            manifest_path.write_bytes(
                (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
            )
            output = root / "tampered-output"
            with self.assertRaises(MarketEvidenceError):
                continue_market_evidence(
                    rules_stage,
                    self._receipt(rules_stage, root / "market.json"),
                    output,
                    evaluated_at="2026-08-31T16:00:00+08:00",
                )
            self.assertFalse(output.exists())

    def test_output_collision_and_nested_symlink_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules_stage = self._rules_stage(root)
            receipt = self._receipt(rules_stage, root / "market.json")
            output = root / "output"
            continue_market_evidence(rules_stage, receipt, output)
            with self.assertRaises(MarketEvidenceError):
                continue_market_evidence(rules_stage, receipt, output)
            real = root / "real"
            (real / "child").mkdir(parents=True)
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(MarketEvidenceError):
                continue_market_evidence(rules_stage, receipt, link / "child" / "output")


if __name__ == "__main__":
    unittest.main()


class UnavailableMetricTest(unittest.TestCase):
    """The EV batch's dead end: Semrush had no KD, and the schema demanded a number."""

    def test_unavailable_kd_fails_the_gate_instead_of_passing_as_zero(self) -> None:
        from src.reddit_radar.metric_value import parse_metric_value, satisfies

        gap = parse_metric_value(
            {"value": None, "provider": "semrush",
             "unavailable_reason": "Semrush US/desktop reports 不可用"},
            "keyword_difficulty", kind="kd",
        )
        # Writing 0 would have passed this check and manufactured a false positive.
        self.assertTrue(satisfies(parse_metric_value({"value": 0}, "kd", kind="kd"), "<=", 45))
        self.assertFalse(satisfies(gap, "<=", 45))
        self.assertEqual(gap.actual["status"], "unavailable")
        self.assertIn("不可用", gap.actual["reason"])
