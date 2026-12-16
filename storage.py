"""SQLite storage and CSV migration for the crypto news project."""

import csv
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "news.db"
CSV_FILE = BASE_DIR / "news.csv"
TOPICS_FILE = BASE_DIR / "topics.json"
MOSCOW = ZoneInfo("Europe/Moscow")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect():
    connection = sqlite3.connect(DB_FILE, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def initialize_database():
    with connect() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS news (
                id INTEGER PRIMARY KEY,
                source TEXT NOT NULL,
                source_type TEXT NOT NULL,
                market TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                published_at_utc TEXT,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                full_summary TEXT NOT NULL DEFAULT '',
                is_relevant INTEGER NOT NULL CHECK (is_relevant IN (0, 1)),
                topics TEXT NOT NULL DEFAULT '[]'
            );
            CREATE INDEX IF NOT EXISTS idx_news_published ON news(published_at_utc);
            CREATE INDEX IF NOT EXISTS idx_news_market ON news(market);
            CREATE INDEX IF NOT EXISTS idx_news_source ON news(source);
            CREATE INDEX IF NOT EXISTS idx_news_relevant ON news(is_relevant);
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS source_runs (
                id INTEGER PRIMARY KEY,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                succeeded INTEGER NOT NULL,
                failed INTEGER NOT NULL,
                errors TEXT NOT NULL DEFAULT '{}'
            );
        """)


def canonicalize_url(url):
    """Drop fragments and utm_* parameters while preserving other query values."""
    parts = urlsplit((url or "").strip())
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if not key.lower().startswith("utm_")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query, doseq=True), ""))


def load_keywords(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip().casefold() for line in lines
            if line.strip() and not line.lstrip().startswith("#")]


def load_topics():
    raw = json.loads(TOPICS_FILE.read_text(encoding="utf-8"))
    return {name: [str(term).strip().casefold() for term in terms if str(term).strip()]
            for name, terms in raw.items()}


def classify(title, full_summary, source_type, keywords, topics):
    text = f"{title or ''} {full_summary or ''}".casefold()
    is_relevant = any(term in text for term in keywords)
    matched_topics = [name for name, terms in topics.items()
                      if any(term in text for term in terms)]
    if source_type == "regulator" and is_relevant and "Регулирование" in topics:
        if "Регулирование" not in matched_topics:
            matched_topics.append("Регулирование")
    return is_relevant, matched_topics


def parse_moscow_csv_time(value):
    if not value:
        return None
    try:
        parsed = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=MOSCOW)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def import_csv():
    """Idempotently import the current CSV snapshot; return (added, total)."""
    if not CSV_FILE.exists():
        raise FileNotFoundError(f"Не найден {CSV_FILE.name}")

    keywords = load_keywords(BASE_DIR / "keywords.txt")
    topics = load_topics()
    now = utc_now()
    added = 0
    with CSV_FILE.open(encoding="utf-8-sig", newline="") as file, connect() as db:
        reader = csv.DictReader(file, delimiter=";")
        required = {"source", "source_type", "market", "title", "url", "published_at", "summary"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError("В CSV нет обязательных колонок: " + ", ".join(sorted(missing)))
        for row in reader:
            url = canonicalize_url(row.get("url", ""))
            title = (row.get("title") or "").strip()
            if not url or not title:
                continue
            summary = (row.get("summary") or "").strip()
            source_type = (row.get("source_type") or "media").strip()
            relevant, matched_topics = classify(title, summary, source_type, keywords, topics)
            cursor = db.execute("""
                INSERT OR IGNORE INTO news
                  (source, source_type, market, title, url, published_at_utc,
                   first_seen_at, last_seen_at, full_summary, is_relevant, topics)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                (row.get("source") or "").strip(), source_type,
                (row.get("market") or "").strip(), title, url,
                parse_moscow_csv_time(row.get("published_at", "")), now, now,
                summary, int(relevant), json.dumps(matched_topics, ensure_ascii=False),
            ))
            added += cursor.rowcount
        total = db.execute("SELECT COUNT(*) FROM news").fetchone()[0]
        db.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES ('csv_import_at', ?)", (now,))
    return added, total


def upsert_articles(articles, seen_at=None):
    """Insert or refresh fetched articles; first_seen and published dates stay fixed."""
    seen_at = seen_at or utc_now()
    keywords = load_keywords(BASE_DIR / "keywords.txt")
    topics = load_topics()
    added = updated = 0
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for article in articles:
            url = canonicalize_url(article.get("url", ""))
            title = (article.get("title") or "").strip()
            if not url or not title:
                continue
            summary = article.get("full_summary") or ""
            relevant, matched_topics = classify(
                title, summary, article.get("source_type", "media"), keywords, topics
            )
            published = article.get("published_at_utc")
            prior = db.execute("SELECT id FROM news WHERE url = ?", (url,)).fetchone()
            if prior is None:
                db.execute("""
                    INSERT INTO news
                      (source, source_type, market, title, url, published_at_utc,
                       first_seen_at, last_seen_at, full_summary, is_relevant, topics)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    article["source"], article["source_type"], article["market"],
                    title, url, published, seen_at, seen_at, summary,
                    int(relevant), json.dumps(matched_topics, ensure_ascii=False),
                ))
                added += 1
            else:
                db.execute("""
                    UPDATE news SET source = ?, source_type = ?, market = ?, title = ?,
                        published_at_utc = COALESCE(published_at_utc, ?), last_seen_at = ?,
                        full_summary = ?, is_relevant = ?, topics = ?
                    WHERE id = ?
                """, (
                    article["source"], article["source_type"], article["market"], title,
                    published, seen_at, summary, int(relevant),
                    json.dumps(matched_topics, ensure_ascii=False), prior["id"],
                ))
                updated += 1
    return added, updated


def record_run(started_at, succeeded, errors, finished_at=None):
    finished_at = finished_at or utc_now()
    with connect() as db:
        db.execute("""
            INSERT INTO source_runs(started_at, finished_at, succeeded, failed, errors)
            VALUES (?, ?, ?, ?, ?)
        """, (started_at, finished_at, succeeded, len(errors),
              json.dumps(errors, ensure_ascii=False)))
        if succeeded:
            db.execute("""
                INSERT INTO metadata(key, value) VALUES ('last_successful_run', ?)
                ON CONFLICT(key) DO UPDATE SET value =
                    CASE WHEN metadata.value > excluded.value THEN metadata.value ELSE excluded.value END
            """, (finished_at,))


def recompute_classification():
    """Re-evaluate stored rows after keyword/topic configuration changes."""
    keywords = load_keywords(BASE_DIR / "keywords.txt")
    topics = load_topics()
    with connect() as db:
        rows = db.execute("SELECT id, title, full_summary, source_type FROM news").fetchall()
        for row in rows:
            relevant, matched_topics = classify(
                row["title"], row["full_summary"], row["source_type"], keywords, topics
            )
            db.execute("UPDATE news SET is_relevant = ?, topics = ? WHERE id = ?", (
                int(relevant), json.dumps(matched_topics, ensure_ascii=False), row["id"]
            ))


def get_news():
    with connect() as db:
        return db.execute("""
            SELECT source, source_type, market, title, url, published_at_utc,
                   first_seen_at, last_seen_at, full_summary, is_relevant, topics
            FROM news
            ORDER BY COALESCE(published_at_utc, first_seen_at) DESC, id DESC
        """).fetchall()


def get_last_successful_run():
    with connect() as db:
        row = db.execute("SELECT value FROM metadata WHERE key = 'last_successful_run'").fetchone()
    return row[0] if row else None


def export_csv():
    """Export every database row using the legacy Excel-friendly format."""
    fields = ["source", "source_type", "market", "title", "url", "published_at",
              "summary", "first_seen_at", "is_relevant", "topics"]
    temporary_path = None
    try:
        # Hold SQLite's writer lock until the atomic CSV replacement completes.
        # Concurrent scheduled/manual runs then cannot leave an older export last.
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""
                SELECT source, source_type, market, title, url, published_at_utc,
                       first_seen_at, full_summary, is_relevant, topics
                FROM news
                ORDER BY COALESCE(published_at_utc, first_seen_at) DESC, id DESC
            """).fetchall()
            fd, temporary_path = tempfile.mkstemp(prefix=".news-", suffix=".csv.tmp", dir=BASE_DIR)
            with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=fields, delimiter=";")
                writer.writeheader()
                for row in rows:
                    if row["published_at_utc"]:
                        published_at = datetime.fromisoformat(row["published_at_utc"]).astimezone(MOSCOW)
                        published_at = published_at.strftime("%Y-%m-%d %H:%M")
                    else:
                        published_at = ""
                    topics = json.loads(row["topics"] or "[]")
                    writer.writerow({
                        "source": row["source"], "source_type": row["source_type"],
                        "market": row["market"], "title": row["title"], "url": row["url"],
                        "published_at": published_at,
                        "summary": row["full_summary"][:300],
                        "first_seen_at": row["first_seen_at"],
                        "is_relevant": bool(row["is_relevant"]),
                        "topics": ", ".join(topics),
                    })
            os.replace(temporary_path, CSV_FILE)
            temporary_path = None
            return len(rows)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
