import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main


class NabzNewsTests(unittest.TestCase):
    def test_parse_feed_extracts_title_and_link(self):
        xml = '''<?xml version="1.0"?>
        <rss version="2.0"><channel><title>Test</title>
        <item><title><![CDATA[خبر <b>مهم</b>]]></title>
        <guid>story-1</guid><link>https://example.com/news/1</link>
        <pubDate>Tue, 09 Dec 2026 10:00:00 GMT</pubDate></item>
        </channel></rss>'''.encode("utf-8")
        items = main.parse_feed("آزمایشی", xml)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "خبر مهم")
        self.assertEqual(items[0].link, "https://example.com/news/1")

    def test_invalid_links_are_skipped(self):
        xml = '''<rss version="2.0"><channel>
        <item><title>خبر بدون لینک</title><link>javascript:alert(1)</link></item>
        </channel></rss>'''.encode("utf-8")
        self.assertEqual(main.parse_feed("آزمایشی", xml), [])

    def test_first_run_only_creates_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            connection = main.open_database(Path(directory) / "state.db")
            item = main.NewsItem("منبع", "id-1", "خبر", "https://example.com/1")
            self.assertEqual(main.mark_baseline(connection, "منبع", [item]), 1)
            self.assertTrue(main.is_source_initialized(connection, "منبع"))
            self.assertEqual(main.unseen_items(connection, "منبع", [item]), [])
            connection.close()

    def test_sent_items_are_deduplicated(self):
        with tempfile.TemporaryDirectory() as directory:
            connection = main.open_database(Path(directory) / "state.db")
            item = main.NewsItem("منبع", "id-1", "خبر", "https://example.com/1")
            main.record_sent(connection, [item, item])
            self.assertEqual(main.unseen_items(connection, "منبع", [item]), [])
            connection.close()

    def test_digest_escapes_html_and_contains_source_link(self):
        item = main.NewsItem("منبع <آزمایشی>", "id-1", "خبر <مهم> & فوری",
                             "https://example.com/a?x=1&y=2")
        message = main.build_digest(item.source, [item])
        self.assertIn("&lt;آزمایشی&gt;", message)
        self.assertIn("خبر &lt;مهم&gt; &amp; فوری", message)
        self.assertIn("https://example.com/a?x=1&amp;y=2", message)

    @patch("main.requests.post")
    def test_telegram_api_error_is_not_treated_as_success(self, mocked_post):
        class FakeResponse:
            def raise_for_status(self):
                return None
            def json(self):
                return {"ok": False, "description": "bot was blocked"}
        mocked_post.return_value = FakeResponse()
        with self.assertRaises(RuntimeError):
            main.send_telegram("123:token", "@NabzNews024", "test")


if __name__ == "__main__":
    unittest.main()
