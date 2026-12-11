from __future__ import annotations

import html
import json
import logging
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import feedparser
import requests
from bs4 import BeautifulSoup

BOT_API = "https://api.telegram.org/bot{token}/{method}"
CHANNEL_USERNAME = os.getenv("NEWS_CHANNEL", "NabzNews024").lstrip("@")
CHANNEL_URL = f"https://t.me/{CHANNEL_USERNAME}"
CHANNEL_PREVIEW_URL = f"https://t.me/s/{CHANNEL_USERNAME}"
ARZNAB_USD_URL = "https://arznab.com/currency/usd"
DB_DEFAULT = "data/nabz_news.db"
REQUEST_TIMEOUT = 18
MAX_NEWS = 5
USER_AGENT = "NabzNewsBot/2.0 (+https://github.com/Kourosh921/Nabz-News-Bot)"

SCHOOL_FEEDS = [
    ("ایرنا", "https://www.irna.ir/rss"),
    ("باشگاه خبرنگاران جوان", "https://www.yjc.ir/fa/rss/allnews"),
    ("تابناک", "https://www.tabnak.ir/fa/rss/allnews"),
    ("ایسنا", "https://www.isna.ir/rss"),
    ("مهر", "https://www.mehrnews.com/rss"),
    ("خبرآنلاین", "https://www.khabaronline.ir/rss"),
]
SCHOOL_TERMS = {
    "مدرسه": 6, "مدارس": 7, "آموزش و پرورش": 6, "دانش آموز": 5,
    "دانش‌آموز": 5, "دانش‌آموزان": 5, "دانش آموزان": 5, "تعطیلی": 4,
    "تعطیل": 3, "غیرحضوری": 5, "غیر حضوری": 5, "امتحان": 3,
    "امتحانات": 4, "معلم": 3, "فرهنگیان": 2, "کلاس درس": 3,
    "شبکه شاد": 4, "شاد": 2, "مدیرکل آموزش": 4, "مدیر مدرسه": 4,
}

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("nabz-news-bot")


@dataclass(frozen=True)
class NewsItem:
    source: str
    item_id: str
    title: str
    link: str
    published: str = ""
    summary: str = ""
    published_ts: float = 0.0


def clean_text(value: str) -> str:
    value = BeautifulSoup(value or "", "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", value).strip()


def is_http_url(value: str) -> bool:
    return value.startswith(("https://", "http://")) and bool(re.match(r"^https?://[^/]+", value))


def parse_feed(source: str, content: bytes) -> list[NewsItem]:
    parsed = feedparser.parse(content)
    items = []
    for entry in parsed.entries:
        title = clean_text(str(entry.get("title", "")))
        link = str(entry.get("link", "")).strip()
        if not title or not is_http_url(link):
            continue
        summary = clean_text(str(entry.get("summary", "")))[:500]
        published = str(entry.get("published") or entry.get("updated") or "")[:100]
        published_ts = 0.0
        parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
        if parsed_time:
            try:
                from calendar import timegm
                published_ts = float(timegm(parsed_time))
            except (TypeError, ValueError, OverflowError):
                pass
        identity = str(entry.get("id") or entry.get("guid") or link or title)
        items.append(NewsItem(source, identity[:500], title[:220], link[:500],
                              published, summary, published_ts))
    return items


def fetch_feed(source: str, url: str) -> list[NewsItem]:
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    items = parse_feed(source, response.content)
    if not items:
        raise ValueError(f"فید {source} خبر قابل‌خواندن نداشت")
    return items


def school_score(item: NewsItem) -> int:
    text = f"{item.title} {item.summary}".replace("ي", "ی").replace("ك", "ک")
    return sum(weight for term, weight in SCHOOL_TERMS.items() if term in text)


def fetch_school_news() -> list[NewsItem]:
    collected, failures = [], []
    with ThreadPoolExecutor(max_workers=min(6, len(SCHOOL_FEEDS))) as pool:
        futures = {pool.submit(fetch_feed, name, url): name for name, url in SCHOOL_FEEDS}
        for future in as_completed(futures):
            try:
                collected.extend(future.result())
            except Exception as exc:
                failures.append(f"{futures[future]}: {exc}")
                log.warning("School feed failed: %s", failures[-1])
    ranked, seen = [], set()
    for item in collected:
        score = school_score(item)
        if score < 3:
            continue
        key = re.sub(r"\W+", "", item.title.casefold())
        if key in seen:
            continue
        seen.add(key)
        ranked.append((score, item.published_ts, item))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
    if not ranked and failures:
        raise RuntimeError("هیچ منبع خبری در دسترس نبود: " + " | ".join(failures[:3]))
    return [row[2] for row in ranked[:MAX_NEWS]]


def fetch_nabz_posts(limit: int = MAX_NEWS) -> list[dict[str, str]]:
    response = requests.get(CHANNEL_PREVIEW_URL, headers={"User-Agent": USER_AGENT},
                            timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    posts = []
    for wrapper in soup.select(".tgme_widget_message_wrap"):
        message = wrapper.select_one(".tgme_widget_message")
        body = wrapper.select_one(".tgme_widget_message_text")
        if not body:
            continue
        text = clean_text(body.get_text(" ", strip=True))
        if not text:
            continue
        date_link = wrapper.select_one(".tgme_widget_message_date")
        link = date_link.get("href", "") if date_link else ""
        if not is_http_url(link):
            post_id = message.get("data-post", "") if message else ""
            link = f"https://t.me/{post_id}" if post_id else CHANNEL_URL
        posts.append({"text": text[:700], "link": link})
    return posts[-limit:][::-1]


def normalize_digits(value: str) -> str:
    return value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
                                         "01234567890123456789"))


def fetch_dollar_price() -> dict[str, str]:
    response = requests.get(ARZNAB_USD_URL, headers={"User-Agent": USER_AGENT},
                            timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    page_text = normalize_digits(BeautifulSoup(response.text, "html.parser").get_text(" ", strip=True))
    price_match = re.search(r"([0-9][0-9٬,،.]*)\s*تومان", page_text)
    if not price_match:
        raise ValueError("قیمت دلار در صفحه ارزناب پیدا نشد؛ ساختار صفحه ممکن است تغییر کرده باشد")
    price = price_match.group(1).replace(",", "٬").replace("،", "٬")
    change_match = re.search(r"([+\-−]?\s*[0-9]+(?:[.,٫][0-9]+)?)\s*%", page_text)
    change = change_match.group(1).replace(" ", "") + "%" if change_match else ""
    checked_match = re.search(r"آخرین بررسی\s*[:：]?\s*([0-9]{1,2}:[0-9]{2})", page_text)
    checked = checked_match.group(1) if checked_match else datetime.now(
        ZoneInfo("Asia/Tehran")).strftime("%H:%M")
    return {"price": price, "change": change, "checked": checked, "source_url": ARZNAB_USD_URL}


def open_database(path: str | Path = DB_DEFAULT) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=20)
    connection.execute("PRAGMA busy_timeout=20000")
    connection.execute("CREATE TABLE IF NOT EXISTS bot_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.commit()
    return connection


def get_update_offset(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT value FROM bot_state WHERE key='update_offset'").fetchone()
    return int(row[0]) if row else 0


def save_update_offset(connection: sqlite3.Connection, offset: int) -> None:
    connection.execute(
        "INSERT INTO bot_state(key, value) VALUES('update_offset', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(offset),))
    connection.commit()


def telegram_call(token: str, method: str, data: dict[str, Any] | None = None) -> Any:
    response = requests.post(BOT_API.format(token=token, method=method),
                             data=data or {}, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API {method} failed: {payload.get('description', 'unknown error')}")
    return payload["result"]


def send_message(token: str, chat_id: int, text: str,
                 keyboard: dict[str, Any] | None = None) -> None:
    data: dict[str, Any] = {"chat_id": chat_id, "text": text[:3900],
                            "parse_mode": "HTML", "disable_web_page_preview": "true"}
    if keyboard:
        data["reply_markup"] = json.dumps(keyboard, ensure_ascii=False)
    telegram_call(token, "sendMessage", data)


def main_keyboard() -> dict[str, Any]:
    return {"inline_keyboard": [
        [{"text": "🎓 ۵ خبر برتر مدارس", "callback_data": "schools"}],
        [{"text": "📰 آخرین اخبار نبض نیوز", "callback_data": "nabz"}],
        [{"text": "💵 قیمت دلار آزاد", "callback_data": "dollar"}],
    ]}


def menu_text() -> str:
    return ("🤖 <b>به ربات نبض نیوز خوش آمدی</b>\n\nاز منوی زیر یکی از خدمات را انتخاب کن:"
            "\n\n🎓 پنج خبر برتر مدارس\n📰 آخرین خبرهای کانال نبض نیوز"
            "\n💵 قیمت دلار آزاد همراه با منبع و زمان دریافت")


def format_school_news(items: list[NewsItem]) -> str:
    if not items:
        return "🎓 <b>خبر مدارس</b>\n\nدر حال حاضر خبر مرتبط و قابل‌تأییدی پیدا نشد. کمی بعد دوباره امتحان کن."
    lines = ["🎓 <b>۵ خبر برتر مدارس</b>", ""]
    for index, item in enumerate(items[:MAX_NEWS], 1):
        lines.append(f'{index}. <a href="{html.escape(item.link, quote=True)}">{html.escape(item.title)}</a>')
        lines.append(f"   <i>منبع: {html.escape(item.source)}</i>")
    lines.extend(["", "📡 خبرها از فید رسانه‌های خبری گردآوری شده‌اند."])
    return "\n".join(lines)


def format_nabz_posts(posts: list[dict[str, str]]) -> str:
    if not posts:
        return "📰 فعلاً پست عمومی قابل‌خواندن از کانال نبض نیوز پیدا نشد."
    lines = ["📰 <b>آخرین خبرهای نبض نیوز</b>", ""]
    for index, post in enumerate(posts[:MAX_NEWS], 1):
        lines.append(f'{index}. <a href="{html.escape(post["link"], quote=True)}">{html.escape(post["text"][:500])}</a>')
    lines.extend(["", f'📡 منبع: <a href="{CHANNEL_URL}">@{html.escape(CHANNEL_USERNAME)}</a>'])
    return "\n".join(lines)


def format_dollar(data: dict[str, str]) -> str:
    change_line = f"\n📊 تغییر روزانه: {html.escape(data['change'])}" if data.get("change") else ""
    return ("💵 <b>قیمت دلار آزاد</b>\n\n"
            f"💲 هر دلار: <b>{html.escape(data['price'])} تومان</b>{change_line}\n"
            f"🕒 زمان بررسی صفحه: {html.escape(data['checked'])} (به وقت تهران)\n\n"
            f'📡 منبع: <a href="{ARZNAB_USD_URL}">ارزناب (Arznab)</a>\n'
            "⚠️ قیمت صرفاً جهت اطلاع است و ممکن است با قیمت معامله تفاوت داشته باشد.")


def answer_callback(token: str, callback_id: str) -> None:
    telegram_call(token, "answerCallbackQuery", {"callback_query_id": callback_id})


def handle_choice(token: str, chat_id: int, choice: str) -> None:
    if choice == "schools":
        send_message(token, chat_id, format_school_news(fetch_school_news()), main_keyboard())
    elif choice == "nabz":
        send_message(token, chat_id, format_nabz_posts(fetch_nabz_posts()), main_keyboard())
    elif choice == "dollar":
        send_message(token, chat_id, format_dollar(fetch_dollar_price()), main_keyboard())
    else:
        send_message(token, chat_id, menu_text(), main_keyboard())


def process_updates(token: str, db_path: str | Path = DB_DEFAULT) -> int:
    connection = open_database(db_path)
    processed = 0
    try:
        updates = telegram_call(token, "getUpdates", {
            "offset": get_update_offset(connection), "timeout": 0,
            "allowed_updates": json.dumps(["message", "callback_query"])})
        for update in updates:
            update_id = int(update["update_id"])
            callback = update.get("callback_query")
            if callback:
                answer_callback(token, callback["id"])
                message = callback.get("message") or {}
                chat = message.get("chat") or {}
                if chat.get("id") is not None:
                    try:
                        handle_choice(token, int(chat["id"]), str(callback.get("data", "")))
                    except Exception as exc:
                        log.exception("Callback handler failed")
                        send_message(token, int(chat["id"]),
                                      "⚠️ دریافت اطلاعات ناموفق بود. لطفاً بعداً دوباره تلاش کن.\n"
                                      f"<code>{html.escape(str(exc)[:250])}</code>", main_keyboard())
            else:
                message = update.get("message") or {}
                chat = message.get("chat") or {}
                command = str(message.get("text", "")).strip().lower()
                if chat.get("id") is not None:
                    chat_id = int(chat["id"])
                    if command.startswith(("/start", "/help")):
                        send_message(token, chat_id, menu_text(), main_keyboard())
                    elif command.startswith(("/schools", "/nabz", "/dollar")):
                        choice = "schools" if command.startswith("/schools") else (
                            "nabz" if command.startswith("/nabz") else "dollar")
                        try:
                            handle_choice(token, chat_id, choice)
                        except Exception as exc:
                            log.exception("Message command handler failed")
                            send_message(token, chat_id,
                                         "⚠️ دریافت اطلاعات ناموفق بود. لطفاً بعداً دوباره تلاش کن.\n"
                                         f"<code>{html.escape(str(exc)[:250])}</code>",
                                         main_keyboard())
                    else:
                        send_message(token, chat_id, "از دکمه‌های منو استفاده کن یا /start را بفرست.",
                                     main_keyboard())
            save_update_offset(connection, update_id + 1)
            processed += 1
    finally:
        connection.close()
    return processed


def main() -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("ERROR: BOT_TOKEN secret is not configured in GitHub Actions.")
    count = process_updates(token, os.getenv("DB_PATH", DB_DEFAULT))
    log.info("Finished successfully; processed %d Telegram updates.", count)


if __name__ == "__main__":
    main()
