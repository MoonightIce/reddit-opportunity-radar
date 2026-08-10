import unittest

from src.reddit_radar.reddit_api import RedditApiConfigError, build_search_url, posts_from_listing, require_bearer_token


class RedditApiTest(unittest.TestCase):
    def test_posts_from_listing_keeps_only_triage_fields(self) -> None:
        listing = {
            "data": {
                "children": [
                    {
                        "data": {
                            "title": "Manual client reminders are painful",
                            "permalink": "/r/bookkeeping/comments/abc/manual_client_reminders/",
                            "subreddit": "bookkeeping",
                            "score": 42,
                            "num_comments": 18,
                            "created_utc": 1782380000,
                            "selftext": "This long body should not be stored.",
                        }
                    }
                ]
            }
        }

        posts = posts_from_listing(listing, source="reddit-api:search")

        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].title, "Manual client reminders are painful")
        self.assertEqual(posts[0].url, "https://www.reddit.com/r/bookkeeping/comments/abc/manual_client_reminders")
        self.assertEqual(posts[0].subreddit, "bookkeeping")
        self.assertEqual(posts[0].source, "reddit-api:search")
        self.assertEqual(posts[0].text, "")
        self.assertEqual(posts[0].review_status, "pending")
        self.assertEqual(posts[0].access_status, "unknown")
        self.assertEqual(posts[0].score, 42)
        self.assertEqual(posts[0].comments, 18)
        self.assertNotIn("long body", posts[0].text)

    def test_build_search_url_limits_batch_and_restricts_to_subreddit(self) -> None:
        url = build_search_url("bookkeeping", "client reminders", limit=25)

        self.assertIn("oauth.reddit.com/r/bookkeeping/search", url)
        self.assertIn("q=client+reminders", url)
        self.assertIn("restrict_sr=1", url)
        self.assertIn("limit=25", url)

    def test_unknown_created_at_is_null(self) -> None:
        listing = {
            "data": {
                "children": [
                    {
                        "data": {
                            "title": "Missing timestamp",
                            "permalink": "/r/bookkeeping/comments/def/missing_timestamp/",
                            "subreddit": "bookkeeping",
                        }
                    }
                ]
            }
        }

        posts = posts_from_listing(listing, source="reddit-api:search")

        self.assertIsNone(posts[0].created_at)

    def test_require_bearer_token_rejects_missing_token(self) -> None:
        with self.assertRaises(RedditApiConfigError):
            require_bearer_token({})


if __name__ == "__main__":
    unittest.main()
