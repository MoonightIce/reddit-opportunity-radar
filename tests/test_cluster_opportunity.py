import unittest
from dataclasses import replace

from src.reddit_radar.clustering import Cluster
from src.reddit_radar.models import CandidatePost, ScoredSignal
from src.reddit_radar.opportunity import build_cards_from_clusters


def _cluster(member_count: int) -> Cluster:
    members = []
    for index in range(member_count):
        candidate = CandidatePost(
            title=f"Client document reminder {index}",
            url=f"https://www.reddit.com/r/bookkeeping/comments/{index:04x}/docs",
            subreddit="bookkeeping",
            text="Reviewed summary of monthly document chasing.",
            source="fixture-source",
            channel="manual-import",
            original_query="client documents",
            discovery_method="fixture",
            batch_id="fixture-batch",
            review_status="reviewed",
            access_status="accessible",
            score=50,
            comments=20,
            created_at="2026-08-10T00:00:00+00:00",
            collected_at="2026-08-10T00:00:00+00:00",
            provenance_complete=True,
        )
        members.append(
            ScoredSignal(
                candidate=candidate,
                total=12,
                matches={"workflow_signal": ["reminder"]},
                recommendation="review-now",
            )
        )
    return Cluster(
        cluster_id="cluster-fixture",
        direction_key="service_operators|document_chasing|time_waste",
        persona_family="subreddit:bookkeeping",
        member_urls=tuple(signal.candidate.url for signal in members),
        matched_tags=("persona:service_operators", "workflow:document_chasing", "problem:time_waste"),
        merge_rationale="same persona and workflow",
        candidate_count=len(members),
        aggregate_score=sum(signal.total for signal in members),
        members=tuple(members),
    )


class ClusterOpportunityTest(unittest.TestCase):
    def test_three_distinct_evidence_urls_build_a_card_with_provenance(self) -> None:
        result = build_cards_from_clusters([_cluster(3)])

        self.assertEqual(len(result.cards), 1)
        card = result.cards[0]
        self.assertTrue(card["card_id"])
        self.assertEqual(card["cluster_id"], "cluster-fixture")
        self.assertEqual(card["target_user"], "r/bookkeeping")
        self.assertEqual(len(card["evidence"]), 3)
        self.assertIn("channel", card["evidence"][0])
        self.assertIn("batch_id", card["evidence"][0])
        self.assertIn("discovery_method", card["evidence"][0])
        self.assertEqual(card["evidence"][0]["batch_id"], "fixture-batch")
        self.assertEqual(card["evidence"][0]["access_status"], "accessible")

    def test_card_workflow_uses_primary_workflow_only(self) -> None:
        cluster = _cluster(3)
        cluster = replace(
            cluster,
            primary_workflow="document_chasing",
            secondary_workflows=("reporting",),
            matched_tags=(
                "persona:service_operators",
                "workflow:document_chasing",
                "workflow:reporting",
                "problem:time_waste",
            ),
        )

        card = build_cards_from_clusters([cluster]).cards[0]

        self.assertEqual(card["repeated_workflow"], "document_chasing")
        self.assertEqual(card["problem_category"], "document_chasing")
        self.assertNotIn("+", card["title"])
        self.assertNotIn("+", card["repeated_workflow"])

    def test_fewer_than_three_evidence_urls_is_rejected_for_review(self) -> None:
        result = build_cards_from_clusters([_cluster(2)])

        self.assertEqual(result.cards, ())
        self.assertEqual(result.rejected[0]["reason"], "insufficient_distinct_evidence")
        self.assertEqual(result.rejected[0]["found"], 2)

    def test_duplicate_member_url_is_not_counted_as_distinct_evidence(self) -> None:
        cluster = _cluster(3)
        duplicate_member = replace(
            cluster.members[2],
            candidate=replace(cluster.members[2].candidate, url=cluster.members[0].candidate.url),
        )
        cluster = replace(cluster, members=(cluster.members[0], cluster.members[1], duplicate_member))

        result = build_cards_from_clusters([cluster])

        self.assertEqual(result.cards, ())
        self.assertEqual(result.rejected[0]["found"], 2)

    def test_clusters_beyond_limit_are_explicitly_queued(self) -> None:
        first = _cluster(3)
        second = replace(_cluster(3), cluster_id="cluster-second")

        result = build_cards_from_clusters([first, second], limit=1)

        self.assertEqual(len(result.cards), 1)
        self.assertEqual(result.rejected[0]["reason"], "card_limit_review_queue")


if __name__ == "__main__":
    unittest.main()
