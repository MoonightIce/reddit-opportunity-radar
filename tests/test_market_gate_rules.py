from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.discovery_plan import _digest
from src.reddit_radar.keyword_cluster import continue_keyword_cluster
from src.reddit_radar.market_gate_rules import (
    MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
    MARKET_GATE_RULES_RECEIPT_SCHEMA,
    MarketGateRulesError,
    continue_market_gate_rules,
)

from tests import test_keyword_cluster
from tests.test_page_review import _page_receipt, _publish_plan, _write_json


ROOT = Path(__file__).resolve().parents[1]


DEFAULT_RULES = {
    "min_search_volume": 100,
    "max_kd": 45,
    "min_cpc": 0.5,
    "cpc_currency": "USD",
    "required_serp_intents": ["commercial", "transactional"],
    "metric_freshness_days": 30,
    "keyword_scope": "all_exact",
    "logic": "all",
}


def _canonical_rules_digest(rules: dict[str, object]) -> str:
    data = json.dumps(rules, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(data).hexdigest()


class MarketGateRulesTest(unittest.TestCase):
    def _keyword_stage(self, root: Path, *, public: bool = False):
        helper = test_keyword_cluster.KeywordClusterTest()
        if not public:
            page = helper._manual_page(root / "manual")
            return continue_keyword_cluster(
                page, helper._receipt(page), root / "keyword"
            ).output_dir
        public_root = root / "public"
        public_root.mkdir(parents=True)
        plan = _publish_plan(
            public_root,
            channels=["public-web-search-receipt"],
            queries=["site:reddit.com/r/bookkeeping client documents"],
        )
        discovery = __import__("src.reddit_radar.discovery_run", fromlist=["run_discovery"]).run_discovery(
            plan, public_root / "discovery"
        )
        template = json.loads((discovery.output_dir / "public-web-search-template.json").read_text())
        public_receipt = root / "public-receipt.json"
        _write_json(
            public_receipt,
            {
                "schema_version": "public_web_search_receipt_v1",
                "batch_id": discovery.stage_manifest["batch_id"],
                "plan_digest": discovery.stage_manifest["plan_digest"],
                "prior_stage_manifest_digest": discovery.stage_manifest["manifest_digest"],
                "provider": "offline-test",
                "actor": {"actor_type": "human", "actor_id": "tester"},
                "observed_at": "2026-08-31T12:00:00+08:00",
                "queries":[{
                    "query_id": template["queries"][0]["query_id"],
                    "results":[{
                        "source_record_id": "public-rules-1",
                        "title": "Recurring client document reminders",
                        "url": "https://www.reddit.com/r/bookkeeping/comments/rules1/documents",
                        "subreddit": "bookkeeping",
                    }],
                }],
            },
        )
        from src.reddit_radar.discovery_continue import continue_public_web_search

        public_page = continue_public_web_search(
            discovery.output_dir, public_receipt, public_root / "public-page"
        )
        page = __import__("src.reddit_radar.page_review", fromlist=["continue_page_review"]).continue_page_review(
            public_page.output_dir,
            _page_receipt(public_page.output_dir),
            public_root / "page",
        )
        return continue_keyword_cluster(
            page.output_dir,
            helper._receipt(page.output_dir),
            public_root / "keyword",
        ).output_dir

    def _rules_receipt(
        self,
        keyword_stage: Path,
        destination: Path,
        *,
        rules: dict[str, object] | None = None,
        extra: dict[str, object] | None = None,
    ) -> Path:
        manifest = json.loads((keyword_stage / "stage-manifest.json").read_text())
        receipt = {
            "schema_version": MARKET_GATE_RULES_RECEIPT_SCHEMA,
            "batch_id": manifest["batch_id"],
            "plan_digest": manifest["plan_digest"],
            "prior_stage_manifest_digest": manifest["manifest_digest"],
            "author": {"actor_type": "human", "actor_id": "market-rules-reviewer"},
            "registered_at": "2026-08-31T14:00:00+08:00",
            "business_model": "Small teams pay for workflow-specific demand capture.",
            "rules": copy.deepcopy(rules or DEFAULT_RULES),
        }
        if extra:
            receipt.update(extra)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write_json(destination, receipt)
        return destination

    def test_manual_rules_registration_republishes_empty_market_template(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyword_stage = self._keyword_stage(root)
            receipt = self._rules_receipt(keyword_stage, root / "rules.json")
            original_receipt_bytes = receipt.read_bytes()

            result = continue_market_gate_rules(keyword_stage, receipt, root / "registered")
            manifest = result.stage_manifest
            self.assertEqual(manifest["stage"], "market_gate_rules")
            self.assertEqual(manifest["state"], "waiting_for_market_evidence")
            self.assertEqual(manifest["waiting_for"], "market_evidence")
            self.assertEqual(manifest["required_next_steps"], ["market_evidence"])
            self.assertEqual(manifest["rules_digest"], _canonical_rules_digest(DEFAULT_RULES))
            self.assertEqual(manifest["market_gate_rules"]["rules_digest"], manifest["rules_digest"])
            self.assertNotIn("passed", manifest)
            self.assertNotIn("failed", manifest)
            self.assertIn("market_evidence_template_binding", manifest["prior_stage"])
            self.assertEqual(
                [name for name in manifest if name.endswith("_binding")],
                ["market_evidence_template_binding"],
            )

            output_receipt = result.output_dir / "market-gate-rules-receipt.json"
            self.assertEqual(output_receipt.read_bytes(), original_receipt_bytes)
            original_market_bytes = (keyword_stage / "market-evidence-template.json").read_bytes()
            archive = result.output_dir / MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME
            self.assertEqual(archive.read_bytes(), original_market_bytes)
            market = json.loads((result.output_dir / "market-evidence-template.json").read_text())
            self.assertEqual(market["rules_digest"], manifest["rules_digest"])
            self.assertEqual(market["rules"], DEFAULT_RULES)
            self.assertEqual(market["business_model"], "Small teams pay for workflow-specific demand capture.")
            self.assertEqual(market["registered_at"], "2026-08-31T14:00:00+08:00")
            self.assertIn("observed_at must be on or after registered_at", market["instructions"])
            self.assertNotIn("status", market)
            self.assertNotIn("passed", market)
            self.assertTrue(
                all(value is None for cluster in market["clusters"] for value in cluster["metric_slots"].values())
            )
            self.assertEqual(
                market["prior_stage_projection_digest"],
                manifest["market_evidence_template_binding"]["sha256"],
            )
            self.assertEqual(manifest["files"][-1], "stage-manifest.json")
            self.assertIn("market-gate-rules-receipt.json", manifest["files"])
            self.assertEqual(manifest["artifacts"], manifest["output_artifacts"])
            old_artifact = manifest["prior_stage"]["artifacts"][MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME]
            self.assertEqual(old_artifact["path"], MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME)
            self.assertEqual(old_artifact["size"], len(original_market_bytes))
            self.assertEqual(
                old_artifact["sha256"],
                "sha256:" + hashlib.sha256(original_market_bytes).hexdigest(),
            )
            self.assertIn(MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME, manifest["artifacts"])
            self.assertNotEqual(
                manifest["artifacts"]["market-evidence-template.json"]["sha256"],
                old_artifact["sha256"],
            )
            for name, descriptor in manifest["artifacts"].items():
                data = (result.output_dir / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor["size"], len(data), name)
                self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest(), name)
            for name, descriptor in manifest["input_artifacts"].items():
                if "path" not in descriptor:
                    continue
                data = (result.output_dir / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor, manifest["artifacts"][name], name)
                self.assertEqual(descriptor["size"], len(data), name)
                self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest(), name)

    def test_duplicate_json_keys_in_receipt_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyword_stage = self._keyword_stage(root)
            normal = self._rules_receipt(keyword_stage, root / "normal.json")
            original = normal.read_text(encoding="utf-8")
            cases = {
                "top-level-business-model": (
                    '  "business_model": "Small teams pay for workflow-specific demand capture.",',
                    '  "business_model": "Small teams pay for workflow-specific demand capture.",\n'
                    '  "business_model": "duplicate",',
                ),
                "author-actor-id": (
                    '    "actor_id": "market-rules-reviewer"',
                    '    "actor_id": "market-rules-reviewer",\n'
                    '    "actor_id": "duplicate"',
                ),
                "rules-min-cpc": (
                    '    "min_cpc": 0.5,',
                    '    "min_cpc": 0.5,\n'
                    '    "min_cpc": 0.75,',
                ),
            }
            for name, (needle, replacement) in cases.items():
                with self.subTest(name=name):
                    receipt = root / f"{name}.json"
                    receipt.write_text(original.replace(needle, replacement, 1), encoding="utf-8")
                    output = root / f"output-{name}"
                    with self.assertRaises(MarketGateRulesError):
                        continue_market_gate_rules(keyword_stage, receipt, output)
                    self.assertFalse(output.exists())
    def test_public_chain_carries_receipt_and_rules_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyword_stage = self._keyword_stage(root, public=True)
            receipt = self._rules_receipt(keyword_stage, root / "rules.json")
            result = continue_market_gate_rules(keyword_stage, receipt, root / "registered")
            self.assertTrue((result.output_dir / "public-web-search-receipt.json").is_file())
            self.assertIn("public-web-search-receipt.json", result.stage_manifest["artifacts"])
            self.assertEqual(
                result.stage_manifest["market_evidence_template_binding"]["sha256"],
                json.loads((result.output_dir / "market-evidence-template.json").read_text())[
                    "prior_stage_projection_digest"
                ],
            )

    def test_typed_rules_and_closed_receipt_boundaries_fail_without_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyword_stage = self._keyword_stage(root)
            cases: list[tuple[str, dict[str, object], dict[str, object] | None]] = [
                ("negative-volume", {"min_search_volume": -1}, None),
                ("bool-volume", {"min_search_volume": True}, None),
                ("kd-high", {"max_kd": 101}, None),
                ("kd-nan", {"max_kd": float("nan")}, None),
                ("cpc-inf", {"min_cpc": float("inf")}, None),
                ("currency", {"cpc_currency": "usd"}, None),
                ("empty-intents", {"required_serp_intents": []}, None),
                ("duplicate-intents", {"required_serp_intents": ["commercial", "commercial"]}, None),
                ("unknown-intent", {"required_serp_intents": ["unknown"]}, None),
                ("freshness-low", {"metric_freshness_days": 0}, None),
                ("freshness-high", {"metric_freshness_days": 366}, None),
                ("scope", {"keyword_scope": "broad"}, None),
                ("logic", {"logic": "any"}, None),
                ("receipt-status", {}, {"status": "passed"}),
                ("receipt-digest", {}, {"rules_digest": "sha256:" + "0" * 64}),
            ]
            for name, overrides, extra in cases:
                with self.subTest(name=name):
                    rules = copy.deepcopy(DEFAULT_RULES)
                    rules.update(overrides)
                    receipt = self._rules_receipt(keyword_stage, root / f"{name}.json", rules=rules, extra=extra)
                    output = root / f"output-{name}"
                    with self.assertRaises(MarketGateRulesError):
                        continue_market_gate_rules(keyword_stage, receipt, output)
                    self.assertFalse(output.exists())

    def test_numeric_lower_and_upper_boundaries_are_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyword_stage = self._keyword_stage(root)
            for index, max_kd, freshness in (("lower", 0, 1), ("upper", 100, 365)):
                rules = copy.deepcopy(DEFAULT_RULES)
                rules.update(
                    {
                        "min_search_volume": 0,
                        "max_kd": max_kd,
                        "min_cpc": 0,
                        "metric_freshness_days": freshness,
                    }
                )
                receipt = self._rules_receipt(keyword_stage, root / f"{index}.json", rules=rules)
                result = continue_market_gate_rules(keyword_stage, receipt, root / f"output-{index}")
                self.assertEqual(result.stage_manifest["rules_digest"], _canonical_rules_digest(rules))

    def test_prior_tamper_resigned_binding_and_output_paths_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = test_keyword_cluster.KeywordClusterTest()._manual_page(root / "tamper")
            keyword_receipt = test_keyword_cluster.KeywordClusterTest()._receipt(page)
            keyword_stage = continue_keyword_cluster(page, keyword_receipt, root / "tamper-keyword").output_dir
            rules = self._rules_receipt(keyword_stage, root / "rules.json")
            market = keyword_stage / "market-evidence-template.json"
            market.write_bytes(market.read_bytes() + b"tamper")
            with self.assertRaises(MarketGateRulesError):
                continue_market_gate_rules(keyword_stage, rules, root / "tampered")
            self.assertFalse((root / "tampered").exists())

            keyword_stage = self._keyword_stage(root / "resigned")
            rules = self._rules_receipt(keyword_stage, root / "resigned-rules.json")
            manifest_path = keyword_stage / "stage-manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["market_evidence_template_binding"]["sha256"] = "sha256:" + "0" * 64
            manifest["manifest_digest"] = _digest(
                {key: value for key, value in manifest.items() if key != "manifest_digest"}
            )
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True) + "\n")
            with self.assertRaises(MarketGateRulesError):
                continue_market_gate_rules(keyword_stage, rules, root / "resigned-output")
            self.assertFalse((root / "resigned-output").exists())

            clean_stage = self._keyword_stage(root / "collision")
            clean_rules = self._rules_receipt(clean_stage, root / "collision-rules.json")
            output = root / "published"
            continue_market_gate_rules(clean_stage, clean_rules, output)
            with self.assertRaises(MarketGateRulesError):
                continue_market_gate_rules(clean_stage, clean_rules, output)
            real = root / "real"
            (real / "child").mkdir(parents=True)
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(MarketGateRulesError):
                continue_market_gate_rules(clean_stage, clean_rules, link / "child" / "output")

    def test_cli_happy_path_is_offline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyword_stage = self._keyword_stage(root)
            receipt = self._rules_receipt(keyword_stage, root / "rules.json")
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "discover",
                    "continue",
                    "--run-dir",
                    str(keyword_stage),
                    "--receipt-kind",
                    "market-gate-rules",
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
            self.assertTrue((root / "cli-output" / "market-evidence-template.json").is_file())


if __name__ == "__main__":
    unittest.main()
