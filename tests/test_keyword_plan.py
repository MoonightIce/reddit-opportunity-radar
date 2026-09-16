"""S1 keyword plan: seed identity, frozen rules, provenance, atomic publish."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_plan import (  # noqa: E402
    KeywordPlanError,
    build_export_template,
    build_keyword_plan,
    validate_rules,
    write_keyword_plan,
)

RULES = {
    "max_kd": 29,
    "min_cpc": 0.1,
    "cpc_currency": "USD",
    "min_search_volume": 600,
    "excluded_intents": ["navigational"],
    "exclude_patterns": ["near me"],
    "rank_by": "kdroi",
    "shortlist_size": 20,
    "rules_source": "docs/keyword-selection-standard.md",
    "rules_rationale": "新域名，无既有权重",
}


_DEFAULT_SEEDS = object()


def _plan(seeds=_DEFAULT_SEEDS, **over):
    if seeds is _DEFAULT_SEEDS:
        seeds = [{"seed_term": "Calculator"}]
    return build_keyword_plan(
        batch_id=over.pop("batch_id", "b-01"),
        seeds=seeds,
        rules={**RULES, **over.pop("rules", {})},
        **over,
    )


class RulesTest(unittest.TestCase):
    def test_provenance_is_mandatory(self) -> None:
        for field in ("rules_source", "rules_rationale"):
            missing = {k: v for k, v in RULES.items() if k != field}
            with self.assertRaises(KeywordPlanError):
                validate_rules(missing)

    def test_blank_provenance_is_rejected(self) -> None:
        with self.assertRaises(KeywordPlanError):
            validate_rules({**RULES, "rules_rationale": "   "})

    def test_rank_formula_is_derived_not_supplied(self) -> None:
        parsed = validate_rules(RULES)
        self.assertEqual(parsed["rank_formula"], "volume * cpc / kd")
        with self.assertRaises(KeywordPlanError):
            validate_rules({**RULES, "rank_by": "cpc"})

    def test_kd_bounds_and_volume_must_be_whole(self) -> None:
        with self.assertRaises(KeywordPlanError):
            validate_rules({**RULES, "max_kd": 101})
        with self.assertRaises(KeywordPlanError):
            validate_rules({**RULES, "min_search_volume": 600.5})

    def test_cannot_exclude_every_intent(self) -> None:
        every = ["informational", "commercial", "transactional", "navigational"]
        with self.assertRaises(KeywordPlanError):
            validate_rules({**RULES, "excluded_intents": every})

    def test_unknown_intent_is_rejected(self) -> None:
        with self.assertRaises(KeywordPlanError):
            validate_rules({**RULES, "excluded_intents": ["shopping"]})


class SeedIdentityTest(unittest.TestCase):
    def test_seed_id_is_stable_across_builds(self) -> None:
        a = _plan()["seed_specs"][0]["seed_id"]
        b = _plan()["seed_specs"][0]["seed_id"]
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("seed_"))

    def test_bare_and_domain_scoped_seeds_differ(self) -> None:
        plan = _plan([
            {"seed_term": "Calculator"},
            {"seed_term": "Calculator", "domain_filter": "ev"},
        ])
        ids = [s["seed_id"] for s in plan["seed_specs"]]
        self.assertNotEqual(ids[0], ids[1])
        self.assertEqual(plan["counts"], {"seeds": 2, "domain_scoped": 1, "bare_seeds": 1})

    def test_locale_change_changes_identity(self) -> None:
        us = _plan()["seed_specs"][0]["seed_id"]
        gb = _plan(country="GB", locale="en-GB")["seed_specs"][0]["seed_id"]
        self.assertNotEqual(us, gb)

    def test_duplicate_seed_is_rejected(self) -> None:
        with self.assertRaises(KeywordPlanError):
            _plan([{"seed_term": "Calculator"}, {"seed_term": "calculator"}])

    def test_caller_supplied_seed_id_is_refused(self) -> None:
        with self.assertRaises(KeywordPlanError):
            _plan([{"seed_term": "Calculator", "seed_id": "seed_forged"}])

    def test_seed_term_is_free_input_not_restricted_to_catalog(self) -> None:
        plan = _plan([{"seed_term": "battery health"}])
        self.assertEqual(plan["seed_specs"][0]["seed_term"], "battery health")


class PlanTest(unittest.TestCase):
    def test_digest_covers_rules(self) -> None:
        strict = _plan()
        loose = _plan(rules={"max_kd": 49})
        self.assertNotEqual(strict["rules_digest"], loose["rules_digest"])
        self.assertNotEqual(strict["plan_digest"], loose["plan_digest"])

    def test_plan_waits_for_the_export_and_carries_no_metrics(self) -> None:
        plan = _plan()
        blob = json.dumps(plan, ensure_ascii=False)
        for metric in ("volume", "keyword_difficulty", "search_volume_value"):
            self.assertNotIn(f'"{metric}":', blob)
        self.assertEqual(plan["state"], "planned")

    def test_invalid_batch_and_empty_seeds_are_rejected(self) -> None:
        with self.assertRaises(KeywordPlanError):
            _plan(batch_id="Bad Batch")
        with self.assertRaises(KeywordPlanError):
            _plan([])


class TemplateTest(unittest.TestCase):
    def test_domain_scoped_seed_becomes_a_combined_query(self) -> None:
        plan = _plan([{"seed_term": "Calculator", "domain_filter": "ev"}])
        lookup = build_export_template(plan)["lookups"][0]
        self.assertEqual(lookup["semrush_query"], "ev Calculator")

    def test_template_states_kept_intents_and_binds_digests(self) -> None:
        plan = _plan()
        tpl = build_export_template(plan)
        self.assertEqual(tpl["plan_digest"], plan["plan_digest"])
        self.assertEqual(tpl["rules_digest"], plan["rules_digest"])
        joined = " ".join(tpl["instructions"])
        self.assertIn("commercial", joined)
        self.assertIn("navigational", joined)


class PublishTest(unittest.TestCase):
    def test_publishes_three_artifacts_and_waits(self) -> None:
        plan = _plan()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run-plan"
            manifest = write_keyword_plan(plan, out)
            self.assertEqual(manifest["waiting_for"], "semrush_export")
            self.assertEqual(
                sorted(p.name for p in out.iterdir()),
                ["keyword-plan.json", "manifest.json", "semrush-export-template.json"],
            )
            for name, art in manifest["output_artifacts"].items():
                self.assertEqual((out / name).stat().st_size, art["size"])

    def test_refuses_to_overwrite_an_existing_directory(self) -> None:
        plan = _plan()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run-plan"
            write_keyword_plan(plan, out)
            with self.assertRaises(KeywordPlanError):
                write_keyword_plan(plan, out)

    def test_tampered_digest_is_refused_and_nothing_is_written(self) -> None:
        plan = dict(_plan())
        plan["rules"] = {**plan["rules"], "max_kd": 90}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run-plan"
            with self.assertRaises(KeywordPlanError):
                write_keyword_plan(plan, out)
            self.assertFalse(out.exists())


class SeedCatalogTest(unittest.TestCase):
    def test_catalog_has_51_sourced_seeds(self) -> None:
        cfg = json.loads((ROOT / "config" / "keyword-seeds.json").read_text("utf-8"))
        self.assertEqual(len(cfg["seeds"]), 51)
        self.assertEqual(len({s["term"] for s in cfg["seeds"]}), 51)
        self.assertIn("未给出遴选标准", cfg["source"]["selection_criteria"])
        for seed in cfg["seeds"]:
            self.assertTrue(seed["meaning"] and seed["user_need"] and seed["collocations"])


class CliTest(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", "-m", "src.reddit_radar.cli", "keyword", "plan", *args],
            cwd=ROOT, capture_output=True, text=True,
        )

    def test_cli_publishes_a_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run-plan"
            done = self._run(
                "--batch-id", "cli-01", "--output-dir", str(out),
                "--seed", "Calculator", "--domain", "ev",
                "--rules-rationale", "新域名",
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            plan = json.loads((out / "keyword-plan.json").read_text("utf-8"))
            self.assertEqual(plan["rules"]["max_kd"], 29)
            self.assertEqual(plan["rules"]["min_search_volume"], 600)
            self.assertEqual(plan["seed_specs"][0]["domain_filter"], "ev")

    def test_cli_requires_a_rationale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            done = self._run(
                "--batch-id", "cli-02", "--output-dir", str(Path(tmp) / "x"),
                "--seed", "Calculator",
            )
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("rules-rationale", done.stderr)

    def test_cli_requires_at_least_one_seed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            done = self._run(
                "--batch-id", "cli-03", "--output-dir", str(Path(tmp) / "x"),
                "--rules-rationale", "新域名",
            )
            self.assertEqual(done.returncode, 2)
            self.assertIn("--seed", done.stderr)

    def test_cli_all_seeds_loads_the_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run-plan"
            done = self._run(
                "--batch-id", "cli-04", "--output-dir", str(out),
                "--all-seeds", "--rules-rationale", "新域名",
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            plan = json.loads((out / "keyword-plan.json").read_text("utf-8"))
            self.assertEqual(plan["counts"]["seeds"], 51)


if __name__ == "__main__":
    unittest.main()
