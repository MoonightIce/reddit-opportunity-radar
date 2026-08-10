import unittest
import csv
from pathlib import Path

from src.reddit_radar.clustering import cluster_scored_candidates
from src.reddit_radar.models import CandidatePost, ScoredSignal
from src.reddit_radar.opportunity import build_cards_from_clusters
from src.reddit_radar.scoring import score_candidate
from src.reddit_radar.storage import load_json


RULES = load_json(Path(__file__).parents[1] / "config" / "cluster_rules.json")


def _signal(index: int, subreddit: str, title: str, text: str, total: int = 10) -> ScoredSignal:
    candidate = CandidatePost(
        title=title,
        url=f"https://www.reddit.com/r/{subreddit}/comments/{index:04x}/thread",
        subreddit=subreddit,
        text=text,
        channel="manual-import",
        original_query="fixture query",
        discovery_method="fixture",
        batch_id="fixture-batch",
        review_status="reviewed",
        access_status="unknown",
        score=total,
        comments=3,
    )
    return ScoredSignal(candidate=candidate, total=total, matches={}, recommendation="review-now")


class ClusteringTest(unittest.TestCase):
    def test_same_persona_and_workflow_merge_into_one_cluster(self) -> None:
        result = cluster_scored_candidates(
            [
                _signal(1, "bookkeeping", "Client follow up is exhausting", "I send a reminder every month."),
                _signal(2, "bookkeeping", "Client follow-up is exhausting too", "I send a reminder every month."),
            ],
            RULES,
        )

        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(result.clusters[0].candidate_count, 2)
        self.assertEqual(result.clusters[0].direction_key, "subreddit:bookkeeping|client_follow_up")
        self.assertIn("workflow:client_follow_up", result.clusters[0].matched_tags)

        member = result.clusters[0].to_dict()["members"][0]
        self.assertEqual(member["channel"], "manual-import")
        self.assertEqual(member["original_query"], "fixture query")
        self.assertEqual(member["batch_id"], "fixture-batch")
        self.assertEqual(member["access_status"], "unknown")
        self.assertEqual(member["primary_workflow"], "client_follow_up")
        self.assertEqual(member["secondary_workflows"], [])
        self.assertIn("matched_terms", member["workflow_selection"])
        self.assertIn("selection_rationale", member["workflow_selection"])
        self.assertIn("merge_contribution", member)
        self.assertLessEqual(len(member["short_summary"]), 500)

    def test_different_persona_or_problem_stays_separate(self) -> None:
        result = cluster_scored_candidates(
            [
                _signal(1, "bookkeeping", "Client document reminders", "I chase receipts every month."),
                _signal(2, "shopify", "Inventory tracking", "I lose track of stock and orders."),
                _signal(3, "bookkeeping", "Billing is too expensive", "Our invoicing tool is too expensive."),
            ],
            RULES,
        )

        self.assertEqual(len(result.clusters), 3)

    def test_same_workflow_different_exact_subreddits_stays_separate(self) -> None:
        result = cluster_scored_candidates(
            [
                _signal(1, "bookkeeping", "Invoicing is manual", "I send invoices every month."),
                _signal(2, "freelance", "Invoicing is manual", "I send invoices every month."),
            ],
            RULES,
        )

        self.assertEqual(len(result.clusters), 2)

    def test_different_workflows_in_the_same_service_subreddit_stay_separate(self) -> None:
        result = cluster_scored_candidates(
            [
                _signal(1, "bookkeeping", "Scheduling appointments is manual", "I schedule client appointments."),
                _signal(2, "bookkeeping", "Chasing client documents", "I chase client documents."),
            ],
            RULES,
        )

        self.assertEqual(len(result.clusters), 2)

    def test_multitag_bridge_uses_one_primary_workflow_without_transitive_merge(self) -> None:
        result = cluster_scored_candidates(
            [
                _signal(1, "shopify", "Inventory stock count", "I track inventory and stock levels."),
                _signal(2, "shopify", "Inventory reporting bridge", "Inventory report stock metrics are manual."),
                _signal(3, "shopify", "Monthly reporting dashboard", "Reporting metrics and analytics are manual."),
            ],
            RULES,
        )

        self.assertEqual(len(result.clusters), 2)
        pure_inventory = next(cluster for cluster in result.clusters if any("0001" in url for url in cluster.member_urls))
        pure_reporting = next(cluster for cluster in result.clusters if any("0003" in url for url in cluster.member_urls))
        bridge = next(cluster for cluster in result.clusters if any("0002" in url for url in cluster.member_urls))
        self.assertNotEqual(pure_inventory.cluster_id, pure_reporting.cluster_id)
        self.assertNotIn("0003", pure_inventory.member_urls)
        self.assertNotIn("0001", pure_reporting.member_urls)
        self.assertEqual(bridge.candidate_count, 2)
        self.assertIn(bridge.primary_workflow, {"inventory", "reporting"})

    def test_primary_workflow_and_exact_persona_define_direction_key(self) -> None:
        result = cluster_scored_candidates(
            [
                _signal(1, "bookkeeping", "Inventory report", "Inventory reporting is manual."),
                _signal(2, "bookkeeping", "Inventory report", "Inventory reporting is manual."),
                _signal(3, "freelance", "Inventory report", "Inventory reporting is manual."),
            ],
            RULES,
        )

        self.assertEqual(len(result.clusters), 2)
        self.assertEqual(
            {cluster.direction_key for cluster in result.clusters},
            {"subreddit:bookkeeping|reporting", "subreddit:freelance|reporting"},
        )

    def test_cluster_output_is_stable_when_input_is_shuffled(self) -> None:
        signals = [
            _signal(1, "bookkeeping", "Client follow up", "I send a reminder."),
            _signal(2, "bookkeeping", "Client documents", "I chase receipts."),
            _signal(3, "shopify", "Inventory reporting", "Stock reporting is manual."),
        ]

        forward = cluster_scored_candidates(signals, RULES)
        reverse = cluster_scored_candidates(list(reversed(signals)), RULES)

        self.assertEqual([item.to_dict() for item in forward.clusters], [item.to_dict() for item in reverse.clusters])

    def test_missing_workflow_enters_unclassified_queue(self) -> None:
        result = cluster_scored_candidates(
            [_signal(1, "bookkeeping", "A broad complaint", "The tool is annoying.")],
            RULES,
        )

        self.assertEqual(result.clusters, ())
        self.assertEqual(result.unclassified[0]["reason"], "no explicit workflow tag")

    @unittest.skipUnless(
        (Path(__file__).parents[1] / "data" / "raw" / "mvp-real-2026-08-10-01" / "candidates.csv").exists(),
        "real history is intentionally not packaged",
    )
    def test_real_batch_dry_run_keeps_single_workflow_direction_and_cards(self) -> None:
        batch_path = Path(__file__).parents[1] / "data" / "raw" / "mvp-real-2026-08-10-01" / "candidates.csv"
        rules = load_json(Path(__file__).parents[1] / "config" / "signals.json")
        with batch_path.open(newline="", encoding="utf-8") as handle:
            signals = tuple(
                score_candidate(CandidatePost.from_mapping(row), rules)
                for row in csv.DictReader(handle)
            )

        clustering = cluster_scored_candidates(signals, RULES)
        cards = build_cards_from_clusters(clustering.clusters)

        self.assertEqual(len(signals), 80)
        self.assertTrue(all("+" not in cluster.direction_key for cluster in clustering.clusters))
        self.assertTrue(all("+" not in card["repeated_workflow"] for card in cards.cards))
        self.assertTrue(all("+" not in card["title"] for card in cards.cards))
        self.assertTrue(all(len(card["evidence"]) >= 3 for card in cards.cards))


if __name__ == "__main__":
    unittest.main()
