import unittest

from src.reddit_radar.collection_plan import build_collection_plan


class CollectionPlanTest(unittest.TestCase):
    def test_build_collection_plan_allocates_target_count_to_high_priority_subreddits(self) -> None:
        sources = {
            "subreddits": [
                {"name": "smallbusiness", "priority": "high", "themes": ["manual workflow", "reporting"]},
                {"name": "freelance", "priority": "high", "themes": ["client collaboration", "invoicing"]},
                {"name": "bookkeeping", "priority": "high", "themes": ["document collection"]},
                {"name": "shopify", "priority": "high", "themes": ["inventory"]},
                {"name": "EtsySellers", "priority": "high", "themes": ["orders"]},
                {"name": "SaaS", "priority": "medium", "themes": ["pricing"]},
            ],
            "theme_keywords": ["manual", "spreadsheet", "too expensive"],
        }

        plan = build_collection_plan(sources, target_count=30)

        self.assertEqual(sum(item["target_count"] for item in plan), 30)
        self.assertEqual([item["subreddit"] for item in plan], ["smallbusiness", "freelance", "bookkeeping", "shopify", "EtsySellers"])
        self.assertTrue(all(item["search_prompts"] for item in plan))


if __name__ == "__main__":
    unittest.main()
