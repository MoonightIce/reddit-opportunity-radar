"""Read a working site's own page inventory instead of inventing candidates."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.competitor_scan import (  # noqa: E402
    CompetitorScanError,
    page_inventory,
    ranked_keywords,
    shared_pages,
    sitemap_urls,
    slug_keywords,
)

INDEX = """<?xml version="1.0"?><sitemapindex>
<sitemap><loc>https://x.com/sm-tools.xml</loc></sitemap>
<sitemap><loc>https://x.com/sm-blog.xml</loc></sitemap>
</sitemapindex>"""
TOOLS = """<?xml version="1.0"?><urlset>
<url><loc>https://x.com/tools/video-compressor</loc></url>
<url><loc>https://x.com/tools/ai-video/text-to-video</loc></url>
<url><loc>https://x.com/tools/ai-video/ai-reel-generator</loc></url>
<url><loc>https://x.com/pt-BR/tools/video-compressor</loc></url>
</urlset>"""
BLOG = """<?xml version="1.0"?><urlset>
<url><loc>https://x.com/blog/how-we-built-it</loc></url>
</urlset>"""


def fake_fetch(url):
    if url.endswith("robots.txt"):
        return "User-agent: *\nSitemap: https://x.com/sitemap.xml\n"
    if url.endswith("sitemap.xml"):
        return INDEX
    if url.endswith("sm-tools.xml"):
        return TOOLS
    if url.endswith("sm-blog.xml"):
        return BLOG
    raise CompetitorScanError(f"unexpected {url}")


class SitemapTest(unittest.TestCase):
    def test_follows_the_index_to_its_children(self):
        urls = sitemap_urls("x.com", fetcher=fake_fetch)
        self.assertEqual(len(urls), 5)
        self.assertIn("https://x.com/tools/ai-video/text-to-video", urls)

    def test_falls_back_to_sitemap_xml_when_robots_declares_none(self):
        def no_robots(url):
            if url.endswith("robots.txt"):
                raise CompetitorScanError("404")
            return fake_fetch(url)
        self.assertEqual(len(sitemap_urls("x.com", fetcher=no_robots)), 5)

    def test_a_site_that_cannot_be_read_raises(self):
        """Unreadable is not the same as a site with no pages."""
        def dead(url):
            raise CompetitorScanError("blocked")
        with self.assertRaises(CompetitorScanError):
            sitemap_urls("x.com", fetcher=dead)

    def test_the_child_budget_is_respected(self):
        seen = []

        def counting(url):
            seen.append(url)
            return fake_fetch(url)
        sitemap_urls("x.com", budget=1, fetcher=counting)
        self.assertNotIn("https://x.com/sm-blog.xml", seen)


class InventoryTest(unittest.TestCase):
    def test_locale_mirrors_are_dropped_by_default(self):
        """Fifteen translations of one page are one page type, not sixteen."""
        inv = page_inventory(sitemap_urls("x.com", fetcher=fake_fetch))
        self.assertEqual(inv["urls_total"], 5)
        self.assertEqual(inv["urls_kept"], 4)
        self.assertEqual(inv["sections"]["tools"], 3)

    def test_depth_is_counted_so_third_level_pages_are_visible(self):
        inv = page_inventory(sitemap_urls("x.com", fetcher=fake_fetch))
        self.assertEqual(inv["depths"], {2: 2, 3: 2})


class SlugTest(unittest.TestCase):
    def test_slugs_become_candidate_keywords(self):
        got = slug_keywords(sitemap_urls("x.com", fetcher=fake_fetch), "tools")
        self.assertIn("text to video", got)
        self.assertIn("ai reel generator", got)

    def test_locale_copies_do_not_duplicate_a_keyword(self):
        got = slug_keywords(sitemap_urls("x.com", fetcher=fake_fetch), "tools")
        self.assertEqual(got.count("video compressor"), 1)


class RankedKeywordsTest(unittest.TestCase):
    def body(self, items, cost=0.0156):
        return {"status_code": 20000, "cost": cost, "tasks": [
            {"status_code": 20000, "result": [{"total_count": 14482, "items": items}]}]}

    def item(self, kw, vol, rank, cpc=1.90):
        return {"keyword_data": {"keyword": kw, "keyword_info": {
                    "search_volume": vol, "cpc": cpc, "competition": "LOW"}},
                "ranked_serp_element": {"serp_item": {
                    "rank_absolute": rank, "url": f"https://x.com/{kw}"}}}

    def test_reads_position_volume_and_the_whole_footprint(self):
        got = ranked_keywords("x.com", login="a", password="b",
                              poster=lambda p: self.body([self.item("webcam test", 90500, 4)]))
        self.assertEqual(got["keywords"][0]["keyword"], "webcam test")
        self.assertEqual(got["keywords"][0]["rank"], 4)
        self.assertEqual(got["keywords"][0]["search_volume"], 90500)
        # total_ranked is the site's footprint; returned is what was paid for.
        self.assertEqual(got["total_ranked"], 14482)
        self.assertEqual(got["returned"], 1)

    def test_the_rank_and_order_filters_are_sent(self):
        seen = []
        ranked_keywords("x.com", login="a", password="b", limit=80, max_rank=5,
                        poster=lambda p: (seen.append(p), self.body([]))[1])
        task = seen[0][0]
        self.assertEqual(task["limit"], 80)
        self.assertEqual(task["filters"][0][2], 5)
        self.assertIn("search_volume,desc", task["order_by"][0])

    def test_a_failed_task_raises_rather_than_reporting_no_keywords(self):
        with self.assertRaises(CompetitorScanError):
            ranked_keywords("x.com", login="a", password="b",
                            poster=lambda p: {"status_code": 20000, "tasks": [
                                {"status_code": 40501, "status_message": "bad"}]})


class SharedPagesTest(unittest.TestCase):
    def test_counts_how_many_sites_built_the_same_page(self):
        got = shared_pages({
            "a.com": ["blur background", "ai art generator"],
            "b.com": ["blur background", "video trimmer"],
            "c.com": ["blur background"],
        })
        self.assertEqual(got[0]["keyword"], "blur background")
        self.assertEqual(got[0]["n_sites"], 3)
        self.assertEqual(got[0]["sites"], ["a.com", "b.com", "c.com"])

    def test_a_page_only_one_site_built_is_not_corroborated(self):
        got = shared_pages({"a.com": ["ai art generator"], "b.com": ["video trimmer"]})
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()
