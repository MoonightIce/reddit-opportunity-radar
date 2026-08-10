import json
import csv
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.pipeline import PipelineError, RunConfig, run


def fixture_rows() -> list[dict]:
    groups = [
        ("bookkeeping", "Client document collection", "I collect client documents and receipts every month."),
        ("freelance", "Invoice billing", "I manage invoices and billing after every project."),
        ("shopify", "Inventory tracking", "I track inventory and stock manually before replenishment."),
        ("EtsySellers", "Order shipments", "I track orders and shipments across a spreadsheet."),
        ("marketing", "Content approval", "I wait for client approval before publishing content."),
    ]
    rows = []
    index = 0
    for subreddit, title, summary in groups:
        for member in range(3):
            index += 1
            rows.append(
                {
                    "title": f"{title} example {member}",
                    "url": f"https://reddit.com/r/{subreddit}/comments/{index:04x}/synthetic-thread/",
                    "subreddit": subreddit,
                    "text": summary,
                    "source": "synthetic-fixture",
                    "channel": "manual-import",
                    "original_query": title.lower(),
                    "discovery_method": "synthetic-fixture",
                    "batch_id": "fixture-batch",
                    "collected_at": "2026-08-10T00:00:00+00:00",
                    "review_status": "reviewed",
                    "access_status": "accessible",
                    "score": 40 + member,
                    "comments": 8 + member,
                    "created_at": "2026-08-09T00:00:00+00:00",
                }
            )
    return rows


class PipelineTest(unittest.TestCase):
    def test_fixture_e2e_publishes_five_clusters_and_cards(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            input_path = root / "synthetic-fixture.json"
            output_dir = root / "batch-output"
            input_path.write_text(json.dumps(fixture_rows()), encoding="utf-8")

            manifest = run(
                RunConfig(
                    input=input_path,
                    output_dir=output_dir,
                    batch_id="fixture-batch",
                    limit=10,
                    require_real_data=True,
                    minimum_count=15,
                    maximum_count=15,
                )
            )

            self.assertEqual(manifest.counts["accepted_count"], 15)
            self.assertEqual(manifest.counts["cluster_count"], 5)
            self.assertEqual(manifest.counts["card_count"], 5)
            self.assertEqual(
                manifest.output_gate,
                {
                    "passed": True,
                    "card_count": 5,
                    "minimum_cards": 5,
                    "maximum_cards": 10,
                    "all_cards_have_minimum_evidence": True,
                    "reasons": [],
                },
            )
            self.assertFalse(manifest.config["real_data_acceptance"])
            self.assertTrue(any("fixture/controlled run" in item for item in manifest.limitations))
            self.assertTrue(all(output_dir.joinpath(name).exists() for name in manifest.files))
            cards = json.loads((output_dir / "opportunity_cards.json").read_text(encoding="utf-8"))
            clusters = json.loads((output_dir / "clusters.json").read_text(encoding="utf-8"))
            self.assertEqual(len(cards), 5)
            self.assertTrue(all(member["access_status"] == "accessible" for cluster in clusters for member in cluster["members"]))
            self.assertTrue(all(len(card["evidence"]) >= 3 for card in cards))
            self.assertTrue(all({"total", "dimensions"} <= set(card["score"]) for card in cards))
            self.assertTrue(all({"url", "subreddit", "signal", "notes"} <= set(card["evidence"][0]) for card in cards))
            self.assertTrue(all(item["access_status"] == "accessible" for card in cards for item in card["evidence"]))
            self.assertEqual(manifest.breakdowns["access_status"], {"accessible": 15})
            disk_manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(disk_manifest["output_gate"], manifest.output_gate)
            report = (output_dir / "opportunity-report.md").read_text(encoding="utf-8")
            self.assertIn("Subreddit:", report)
            self.assertIn("Channel:", report)
            self.assertIn("Original query:", report)
            self.assertIn("Signal contribution:", report)
            self.assertIn("client document collection", report)
            review_notes = (output_dir / "review-notes.md").read_text(encoding="utf-8")
            self.assertIn("## Unclassified Review Queue", review_notes)
            self.assertIn("## Insufficient Evidence Cluster Queue", review_notes)
            self.assertIn("## Card Limit Review Queue", review_notes)
            self.assertIn("## Manifest Limitations", review_notes)
            self.assertIn("synthetic-fixture", (output_dir / "normalized_candidates.json").read_text(encoding="utf-8"))
            manifest_text = (output_dir / "manifest.json").read_text(encoding="utf-8")
            self.assertNotIn("REDDIT_BEARER_TOKEN", manifest_text)
            self.assertNotIn("/Users/", manifest_text)

    def test_failed_gate_does_not_publish_output_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            input_path = root / "invalid.json"
            output_dir = root / "batch-output"
            row = fixture_rows()[0]
            row["review_status"] = "pending"
            row["batch_id"] = "invalid-batch"
            input_path.write_text(json.dumps([row]), encoding="utf-8")

            with self.assertRaises(PipelineError) as context:
                run(
                    RunConfig(
                        input=input_path,
                        output_dir=output_dir,
                        batch_id="invalid-batch",
                        require_real_data=True,
                        minimum_count=1,
                        maximum_count=1,
                    )
                )

            self.assertIn("real-data gate failed", str(context.exception))
            self.assertFalse(output_dir.exists())
            self.assertEqual(list(root.glob(".batch-output.staging-*")), [])

    def test_existing_output_directory_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            input_path = root / "fixture.json"
            output_dir = root / "batch-output"
            output_dir.mkdir()
            marker = output_dir / "existing.txt"
            marker.write_text("keep", encoding="utf-8")
            input_path.write_text(json.dumps(fixture_rows()), encoding="utf-8")

            with self.assertRaises(PipelineError):
                run(RunConfig(input_path, output_dir, "existing-batch"))

            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_non_real_run_keeps_pending_clusters_in_review_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            input_path = root / "pending.json"
            output_dir = root / "batch-output"
            row = fixture_rows()[0]
            row["review_status"] = "pending"
            row["batch_id"] = "pending-batch"
            input_path.write_text(json.dumps([row]), encoding="utf-8")

            manifest = run(RunConfig(input_path, output_dir, "pending-batch"))

            self.assertEqual(manifest.counts["card_count"], 0)
            self.assertEqual(manifest.counts["card_rejected_count"], 1)
            self.assertEqual(manifest.rejection_summary[0]["reason"], "pending_manual_review")
            self.assertFalse(manifest.output_gate["passed"])
            self.assertIn("below minimum", manifest.output_gate["reasons"][0])
            review_notes = (output_dir / "review-notes.md").read_text(encoding="utf-8")
            self.assertIn("## Pending Manual Review Queue", review_notes)
            self.assertIn("pending_manual_review", review_notes)

    def test_synthetic_csv_without_provenance_boolean_publishes_controlled_run(self) -> None:
        fields = [
            "title", "url", "subreddit", "text", "source", "channel",
            "original_query", "discovery_method", "batch_id", "collected_at",
            "review_status", "access_status", "score", "comments", "created_at",
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            input_path = root / "synthetic-fixture.csv"
            output_dir = root / "csv-output"
            with input_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for row in fixture_rows():
                    csv_row = {key: row.get(key, "") for key in fields}
                    csv_row["created_at"] = ""
                    writer.writerow(csv_row)

            manifest = run(
                RunConfig(
                    input=input_path,
                    output_dir=output_dir,
                    batch_id="fixture-batch",
                    require_real_data=True,
                    minimum_count=15,
                    maximum_count=15,
                )
            )

            self.assertEqual(manifest.counts["card_count"], 5)
            self.assertFalse(manifest.config["real_data_acceptance"])
            self.assertTrue(any("fixture/controlled run" in item for item in manifest.limitations))
            normalized = json.loads((output_dir / "normalized_candidates.json").read_text(encoding="utf-8"))
            self.assertTrue(all(row["provenance_complete"] for row in normalized))
            self.assertTrue(all(row["created_at"] is None for row in normalized))


if __name__ == "__main__":
    unittest.main()
