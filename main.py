from __future__ import annotations

import hashlib
import html
import logging
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import feedparser
import requests

CHANNEL_DEFAULT = "@NabzNews024"
DB_DEFAULT = "data/nabz_news.db"
MAX_PER_SOURCE_DEFAULT = 5
FEED_TIMEOUT = 18
TELEGRAM_TIMEOUT = 25
USER_AGENT = "NabzNewsBot/1.0 (+https://github.com/Kourosh921/Nabz-News-Bot)"

DEFAULT_FEEDS = [
    ("ایرنا", "https://www.irna.ir/rss"),
    ("باشگاه خبرنگاران جوان", "https://www.yjc.ir/fa/rss/allnews"),
    ("تابناک", "https://www.tabnak.ir/fa/rss/allnews"),
    ("ایسنا", "https://www.isna.ir/rss"),
    ("مهر", "https://www.mehrnews.com/rss"),
    ("خبرآنلاین", "https://www.khabaronline.ir/rss"),
]

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("nabz-news")


@dataclass(frozen=True)
class NewsItem:
    source: str
    item_id: str
    title: str
    link: str
    published: str = ""


def is_http_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
    except ValueError:
        return False


def configured_feeds() -> list[tuple[str, str]]:
    raw = os.getenv("RSS_FEEDS", "").strip()
    if not raw:
        return DEFAULT_FEEDS.copy()
    feeds = []
    for part in raw.split(","):
        if "|" not in part:
            raise ValueError("RSS_FEEDS format must be Name|URL,Name|URL")
        name, url = (piece.strip() for piece in part.split("|", 1))
        if not name or not is_http_url(url):
            raise ValueError(f"Invalid RSS feed configuration: {part!r}")
        feeds.append((name, url))
    if not feeds:
        raise ValueError("RSS_FEEDS contains no feeds")
    return feeds


def clean_title(value: str) -> str:
    value = re.sub(r"<[^>]*>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def entry_identity(entry: dict) -> str:
    identity = str(entry.get("id") or entry.get("guid") or entry.get("link") or "").strip()
    if not identity:
        identity = f"{entry.get('title', '')}|{entry.get('published', '')}"
    return hashlib.sha256(identity.encode("utf-8", errors="replace")).hexdigest()


def parse_feed(source: str, content: bytes) -> list[NewsItem]:
    parsed = feedparser.parse(content)
    items = []
    for entry in parsed.entries:
        title = clean_title(str(entry.get("title", "")))
        link = str(entry.get("link", "")).strip()
        if not title or not is_http_url(link):
            continue
        items.append(NewsItem(
            source=source,
            item_id=entry_identity(entry),
            title=title[:180],
            link=link[:500],
            published=str(entry.get("published") or entry.get("updated") or "")[:100],
        ))
    if getattr(parsed, "bozo", False) and not items:
        raise ValueError(f"RSS parsing failed: {getattr(parsed, 'bozo_exception', 'invalid XML')}")
    return items


def fetch_feed(source: str, url: str) -> list[NewsItem]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
    }
    last_error = None
    for attempt in range(1, 4):
        try:
            response = requests.get(url, headers=headers, timeout=FEED_TIMEOUT)
            response.raise_for_status()
            items = parse_feed(source, response.content)
            if not items:
                raise ValueError("RSS returned no usable entries")
            log.info("%s: fetched %d entries", source, len(items))
            return items
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            log.warning("%s attempt %d/3 failed: %s", source, attempt, exc)
            if attempt < 3:
                time.sleep(attempt)
    raise RuntimeError(f"{source}: feed unavailable after 3 attempts: {last_error}")


def open_database(path: str | Path) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=20)
    connection.execute("PRAGMA journal_mode=DELETE")
    connection.execute("PRAGMA busy_timeout=20000")
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS sent_items (
            source TEXT NOT NULL,
            item_id TEXT NOT NULL,
            title TEXT NOT NULL,
            link TEXT NOT NULL,
            published TEXT NOT NULL DEFAULT '',
            recorded_at TEXT NOT NULL,
            PRIMARY KEY (source, item_id)
        );
        CREATE TABLE IF NOT EXISTS initialized_sources (
            source TEXT PRIMARY KEY,
            initialized_at TEXT NOT NULL
        );
    """)
    connection.commit()
    return connection


def is_source_initialized(connection: sqlite3.Connection, source: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM initialized_sources WHERE source = ?", (source,)
    ).fetchone() is not None


def mark_baseline(connection: sqlite3.Connection, source: str, items: list[NewsItem]) -> int:
    now = datetime.now(timezone.utc).isoformat()
    connection.executemany("""
        INSERT OR IGNORE INTO sent_items
        (source, item_id, title, link, published, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, [(x.source, x.item_id, x.title, x.link, x.published, now) for x in items])
    connection.execute(
        "INSERT OR IGNORE INTO initialized_sources (source, initialized_at) VALUES (?, ?)",
        (source, now),
    )
    connection.commit()
    return len(items)


def unseen_items(connection: sqlite3.Connection, source: str, items: list[NewsItem]) -> list[NewsItem]:
    result = []
    for item in items:
        found = connection.execute(
            "SELECT 1 FROM sent_items WHERE source = ? AND item_id = ?",
            (source, item.item_id),
        ).fetchone()
        if not found:
            result.append(item)
    return result


def record_sent(connection: sqlite3.Connection, items: list[NewsItem]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    connection.executemany("""
        INSERT OR IGNORE INTO sent_items
        (source, item_id, title, link, published, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, [(x.source, x.item_id, x.title, x.link, x.published, now) for x in items])
    connection.commit()


def build_digest(source: str, items: list[NewsItem]) -> str:
    lines = [f"📰 <b>{html.escape(source)}</b> | نبض نیوز", ""]
    for index, item in enumerate(items, start=1):
        title = html.escape(item.title[:180])
        link = html.escape(item.link, quote=True)
        lines.append(f'{index}. <a href="{link}">{title}</a>')
    lines.extend(["", "📡 منبع: RSS رسانه", "@NabzNews024"])
    message = "\n".join(lines)
    if len(message) > 3900:
        raise ValueError("Digest exceeds Telegram safe message length")
    return message


def send_telegram(token: str, channel: str, message: str) -> None:
    if not token.strip():
        raise ValueError("BOT_TOKEN is missing; configure it as a GitHub Actions secret")
    if not channel.strip():
        raise ValueError("CHANNEL_ID is empty")
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={
            "chat_id": channel,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        },
        timeout=TELEGRAM_TIMEOUT,
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("Telegram returned a non-JSON response") from exc
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram rejected message: {payload}")


def run_once(
    token: str,
    channel: str,
    db_path: str | Path = DB_DEFAULT,
    feeds: list[tuple[str, str]] | None = None,
    max_per_source: int = MAX_PER_SOURCE_DEFAULT,
) -> dict[str, int]:
    if max_per_source < 1:
        raise ValueError("MAX_PER_SOURCE must be at least 1")
    feed_list = feeds if feeds is not None else configured_feeds()
    if not feed_list:
        raise ValueError("No RSS feeds configured")

    fetched = {}
    failures = []
    with ThreadPoolExecutor(max_workers=min(6, len(feed_list))) as executor:
        futures = {executor.submit(fetch_feed, name, url): name for name, url in feed_list}
        for future in as_completed(futures):
            source = futures[future]
            try:
                fetched[source] = future.result()
            except Exception as exc:
                failures.append(f"{source}: {exc}")
                log.error("FEED FAILED: %s", failures[-1])

    if not fetched:
        raise RuntimeError("All RSS feeds failed; nothing was published")

    counts = {"feeds_ok": len(fetched), "baseline": 0, "sent": 0, "failed": len(failures)}
    connection = open_database(db_path)
    try:
        for source, _url in feed_list:
            if source not in fetched:
                continue
            current = fetched[source]
            if not is_source_initialized(connection, source):
                counts["baseline"] += mark_baseline(connection, source, current)
                log.info("%s: baseline saved; old stories were not published", source)
                continue

            new_items = unseen_items(connection, source, current)[:max_per_source]
            if not new_items:
                log.info("%s: no new stories", source)
                continue
            try:
                send_telegram(token, channel, build_digest(source, new_items))
            except Exception as exc:
                failures.append(f"{source}: Telegram send failed: {exc}")
                counts["failed"] += 1
                log.exception("TELEGRAM SEND FAILED: %s", source)
                continue
            record_sent(connection, new_items)
            counts["sent"] += len(new_items)
            log.info("%s: published %d new stories", source, len(new_items))
    finally:
        connection.close()

    log.info("SUMMARY feeds_ok=%d baseline=%d sent=%d failed=%d",
             counts["feeds_ok"], counts["baseline"], counts["sent"], counts["failed"])
    if failures:
        raise RuntimeError("Some feeds or sends failed: " + " || ".join(failures))
    return counts


def main() -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    channel = os.getenv("CHANNEL_ID", CHANNEL_DEFAULT).strip()
    db_path = os.getenv("DB_PATH", DB_DEFAULT)
    max_per_source = int(os.getenv("MAX_PER_SOURCE", str(MAX_PER_SOURCE_DEFAULT)))
    if not token:
        raise SystemExit("ERROR: BOT_TOKEN secret is not configured.")
    result = run_once(token, channel, db_path, max_per_source=max_per_source)
    log.info("Finished successfully: %s", result)


if __name__ == "__main__":
    main()
