import tempfile
import unittest
from pathlib import Path

import main


class NabzNewsBotTests(unittest.TestCase):
    def test_school_score_prioritizes_school_specific_headlines(self):
        school = main.NewsItem("ایسنا", "1", "تعطیلی مدارس استان اعلام شد", "https://example.com/1")
        unrelated = main.NewsItem("ایسنا", "2", "قیمت خودرو در بازار امروز", "https://example.com/2")
        self.assertGreater(main.school_score(school), 0)
        self.assertEqual(main.school_score(unrelated), 0)

    def test_main_keyboard_has_three_services(self):
        rows = main.main_keyboard()["inline_keyboard"]
        callbacks = [button["callback_data"] for row in rows for button in row]
        self.assertEqual(callbacks, ["schools", "nabz", "dollar"])

    def test_school_digest_shows_source_for_each_story(self):
        items = [main.NewsItem("ایسنا", "id", "تعطیلی مدارس", "https://example.com/news")]
        message = main.format_school_news(items)
        self.assertIn("منبع: ایسنا", message)
        self.assertIn("https://example.com/news", message)

    def test_nabz_digest_includes_channel_source(self):
        message = main.format_nabz_posts([{"text": "خبر آزمایشی", "link": "https://t.me/NabzNews024/1"}])
        self.assertIn("خبر آزمایشی", message)
        self.assertIn("@NabzNews024", message)

    def test_dollar_message_names_price_source_and_toman(self):
        message = main.format_dollar({"price": "300٬000", "change": "+1.2%", "checked": "12:30"})
        self.assertIn("300٬000 تومان", message)
        self.assertIn("ارزناب", message)
        self.assertIn("12:30", message)

    def test_update_offset_is_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            connection = main.open_database(Path(directory) / "state.db")
            self.assertEqual(main.get_update_offset(connection), 0)
            main.save_update_offset(connection, 123)
            self.assertEqual(main.get_update_offset(connection), 123)
            connection.close()

    def test_persian_digits_are_normalized(self):
        self.assertEqual(main.normalize_digits("۱۲۳۴۵۶۷۸۹۰"), "1234567890")


if __name__ == "__main__":
    unittest.main()
