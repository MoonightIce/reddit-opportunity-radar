"""S3: the five vetoes, and the coverage discipline that makes them meaningful."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_import import import_semrush_exports  # noqa: E402
from src.reddit_radar.keyword_plan import build_keyword_plan, write_keyword_plan  # noqa: E402
from src.reddit_radar.serp_verification import (  # noqa: E402
    SCHEMA_VERSION,
    VETOES,
    SerpVerificationError,
    build_verification_template,
    import_serp_verification,
)

RULES = {
    "max_kd": 29, "min_cpc": 0.1, "cpc_currency": "USD", "min_search_volume": 600,
    "excluded_intents": ["navigational"], "exclude_patterns": ["near me"],
    "rank_by": "kdroi", "shortlist_size": 20,
    "rules_source": "docs/keyword-selection-standard.md", "rules_rationale": "新域名",
}
CSV = ("Keyword,Intent,Volume,Keyword Difficulty,CPC\n"
       "mortgage calculator,Commercial,6600,14,1.71\n"
       "paycheck calculator,Commercial,5400,18,2.64\n")
AGENT = {"actor_type": "agent", "actor_id": "claude-code"}
PASSING = {field: ok for field, ok, _, _ in VETOES}


class _Chain:
    """plan -> import -> the run-dir S3 consumes."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        plan = build_keyword_plan(batch_id="v-01", seeds=[{"seed_term": "Calculator"}], rules=RULES)
        write_keyword_plan(plan, tmp / "plan")
        seed = plan["seed_specs"][0]["seed_id"]
        exports = tmp / "exports"
        exports.mkdir()
        (exports / f"{seed}.csv").write_text(CSV, encoding="utf-8")
        import_semrush_exports(tmp / "plan", [exports / f"{seed}.csv"], tmp / "rank")
        self.rank = tmp / "rank"
        self.ranking = json.loads((self.rank / "ranked-keywords.json").read_text("utf-8"))

    def item(self, keyword: str, **overrides):
        entry = {
            "keyword": keyword, "observed_at": "2026-09-16T17:00:00+08:00",
            "provider": "google", "country": "US", "device": "desktop", "reviewer": AGENT,
        }
        for field, ok in PASSING.items():
            entry[field] = {"verdict": overrides.get(field, ok), "evidence": "实际观测"}
        return entry

    def receipt(self, items, out="receipt.json", **over):
        payload = {
            "schema_version": SCHEMA_VERSION, "batch_id": self.ranking["batch_id"],
            "ranking_digest": self.ranking["ranking_digest"], "author": AGENT, "items": items,
        }
        payload.update(over)
        path = self.tmp / out
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def all_items(self, **per_keyword):
        short = json.loads((self.rank / "shortlist.json").read_text("utf-8"))["keywords"]
        return [self.item(r["keyword"], **per_keyword.get(r["keyword"], {})) for r in short]

    def run(self, path: Path, out="verify"):
        return import_serp_verification(self.rank, path, self.tmp / out)


class VetoTest(unittest.TestCase):
    def test_each_veto_blocks_on_its_own(self) -> None:
        for field, _ok, bad, _why in VETOES:
            with tempfile.TemporaryDirectory() as tmp:
                c = _Chain(Path(tmp))
                items = c.all_items(**{"mortgage calculator": {field: bad}})
                manifest = c.run(c.receipt(items))
                self.assertEqual(manifest["counts"]["vetoed"], 1, field)
                self.assertEqual(manifest["vetoed_by_check"], {field: 1}, field)

    def test_all_clear_passes_everything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            manifest = c.run(c.receipt(c.all_items()))
            self.assertEqual(manifest["counts"]["vetoed"], 0)
            self.assertEqual(manifest["counts"]["cleared"], 2)
            cleared = json.loads((Path(tmp) / "verify" / "cleared-keywords.json").read_text("utf-8"))
            self.assertEqual(len(cleared["keywords"]), 2)

    def test_multiple_vetoes_are_all_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items(**{"mortgage calculator": {"seasonality": "seasonal",
                                                           "monetizable": "no"}})
            manifest = c.run(c.receipt(items))
            self.assertEqual(manifest["vetoed_by_check"], {"monetizable": 1, "seasonality": 1})
            verification = json.loads(
                (Path(tmp) / "verify" / "serp-verification.json").read_text("utf-8"))
            row = next(r for r in verification["results"] if r["keyword"] == "mortgage calculator")
            self.assertEqual(len(row["vetoes"]), 2)
            self.assertTrue(all(v["reason"] for v in row["vetoes"]))


class DisciplineTest(unittest.TestCase):
    def test_receipt_must_cover_the_shortlist_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            with self.assertRaises(SerpVerificationError) as ctx:
                c.run(c.receipt(c.all_items()[:1]))
            self.assertIn("missing", str(ctx.exception))

    def test_extra_keyword_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items() + [c.item("not shortlisted")]
            with self.assertRaises(SerpVerificationError) as ctx:
                c.run(c.receipt(items))
            self.assertIn("unexpected", str(ctx.exception))

    def test_duplicate_keyword_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items()
            with self.assertRaises(SerpVerificationError):
                c.run(c.receipt(items + [items[0]]))

    def test_every_check_needs_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items()
            items[0]["seasonality"]["evidence"] = "   "
            with self.assertRaises(SerpVerificationError) as ctx:
                c.run(c.receipt(items))
            self.assertIn("evidence", str(ctx.exception))

    def test_unknown_verdict_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items()
            items[0]["monetizable"]["verdict"] = "maybe"
            with self.assertRaises(SerpVerificationError):
                c.run(c.receipt(items))

    def test_missing_a_whole_check_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items()
            del items[0]["authority_pressure"]
            with self.assertRaises(SerpVerificationError):
                c.run(c.receipt(items))

    def test_receipt_must_be_bound_to_this_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            path = c.receipt(c.all_items(), ranking_digest="sha256:" + "0" * 64)
            with self.assertRaises(SerpVerificationError) as ctx:
                c.run(path)
            self.assertIn("not bound", str(ctx.exception))

    def test_common_phrasing_kd_may_be_unavailable_but_must_be_typed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items()
            items[0]["common_phrasing"]["detail"] = {
                "kd": {"value": None, "unavailable_reason": "未在 Semrush 命中"}}
            c.run(c.receipt(items))            # a stated gap is acceptable
            items[1]["common_phrasing"]["detail"] = {"kd": {"value": None}}
            with self.assertRaises(SerpVerificationError):
                c.run(c.receipt(items), out="verify2")   # an unexplained null is not


class PublishTest(unittest.TestCase):
    def test_binds_every_upstream_digest_and_closes_the_chain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            manifest = c.run(c.receipt(c.all_items()))
            prior = json.loads((c.rank / "manifest.json").read_text("utf-8"))
            self.assertEqual(manifest["ranking_digest"], c.ranking["ranking_digest"])
            self.assertEqual(manifest["plan_digest"], c.ranking["plan_digest"])
            self.assertEqual(manifest["rules_digest"], c.ranking["rules_digest"])
            self.assertEqual(manifest["prior_stage_manifest_digest"], prior["manifest_digest"])
            self.assertIsNone(manifest["waiting_for"])

    def test_template_lists_every_check_and_shortlisted_keyword(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            tpl = build_verification_template(c.rank)
            self.assertEqual({x["field"] for x in tpl["checks"]}, {f for f, *_ in VETOES})
            self.assertEqual(len(tpl["keywords"]), 2)
            self.assertIn("不要凭印象判断", " ".join(tpl["instructions"]))

    def test_refuses_to_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            path = c.receipt(c.all_items())
            c.run(path)
            with self.assertRaises(SerpVerificationError):
                c.run(path)


class CliTest(unittest.TestCase):
    def test_cli_template_then_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            base = [sys.executable, "-B", "-m", "src.reddit_radar.cli", "keyword", "verify",
                    "--run-dir", str(c.rank)]
            made = subprocess.run(base + ["--template", str(Path(tmp) / "t.json")],
                                  cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(made.returncode, 0, made.stderr)
            done = subprocess.run(
                base + ["--receipt", str(c.receipt(c.all_items())),
                        "--output-dir", str(Path(tmp) / "v")],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("2/2 cleared", done.stdout)


if __name__ == "__main__":
    unittest.main()


class UnverifiedTest(unittest.TestCase):
    """"Could not establish" is not "passed", and not the same fact as a veto."""

    def test_unverified_withholds_clearance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items(**{"mortgage calculator": {"seasonality": "unverified"}})
            manifest = c.run(c.receipt(items))
            self.assertEqual(manifest["counts"]["cleared"], 1)
            self.assertEqual(manifest["counts"]["incomplete"], 1)
            self.assertEqual(manifest["counts"]["vetoed"], 0)
            self.assertEqual(manifest["unverified_by_check"], {"seasonality": 1})

    def test_incomplete_keyword_is_not_in_the_cleared_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items(**{"mortgage calculator": {"monetizable": "unverified"}})
            c.run(c.receipt(items))
            cleared = json.loads(
                (Path(tmp) / "verify" / "cleared-keywords.json").read_text("utf-8"))
            self.assertNotIn("mortgage calculator", cleared["keywords"])

    def test_a_veto_outranks_an_unverified_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items(**{"mortgage calculator": {
                "seasonality": "seasonal", "monetizable": "unverified"}})
            manifest = c.run(c.receipt(items))
            self.assertEqual(manifest["counts"]["vetoed"], 1)
            self.assertEqual(manifest["counts"]["incomplete"], 0)
            verification = json.loads(
                (Path(tmp) / "verify" / "serp-verification.json").read_text("utf-8"))
            row = next(r for r in verification["results"]
                       if r["keyword"] == "mortgage calculator")
            self.assertEqual(row["verdict"], "vetoed")
            # both facts survive in the record
            self.assertEqual([v["check"] for v in row["vetoes"]], ["seasonality"])
            self.assertEqual([u["check"] for u in row["unverified"]], ["monetizable"])

    def test_unverified_and_vetoed_are_counted_separately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items(**{
                "mortgage calculator": {"seasonality": "seasonal"},
                "paycheck calculator": {"seasonality": "unverified"}})
            manifest = c.run(c.receipt(items))
            self.assertEqual(manifest["vetoed_by_check"], {"seasonality": 1})
            self.assertEqual(manifest["unverified_by_check"], {"seasonality": 1})

    def test_unverified_still_needs_evidence(self) -> None:
        """Otherwise it is indistinguishable from nobody looking."""
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items()
            items[0]["seasonality"] = {"verdict": "unverified", "evidence": "  "}
            with self.assertRaises(SerpVerificationError):
                c.run(c.receipt(items))

    def test_unknown_verdict_still_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c = _Chain(Path(tmp))
            items = c.all_items()
            items[0]["seasonality"]["verdict"] = "probably fine"
            with self.assertRaises(SerpVerificationError) as ctx:
                c.run(c.receipt(items))
            self.assertIn("unverified", str(ctx.exception))
