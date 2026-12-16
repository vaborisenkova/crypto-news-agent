"""Собирает новости о криптовалютах из RSS-лент и сохраняет их в news.csv.

Запуск: .venv/bin/python news_parser.py
Источники лежат в sources.json, ключевые слова — в keywords.txt.

Коды завершения:
  0 — ответили все источники;
  1 — не собрано ни одной новости, news.csv не изменён;
  2 — часть источников упала, новости остальных сохранены.
"""

import html
import json
import logging
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from storage import (
    export_csv,
    get_news,
    initialize_database,
    import_csv,
    record_run,
    recompute_classification,
    canonicalize_url,
    upsert_articles,
    utc_now,
)

BASE_DIR = Path(__file__).resolve().parent
SOURCES_FILE = BASE_DIR / "sources.json"
OUTPUT_FILE = BASE_DIR / "news.csv"
LOG_FILE = BASE_DIR / "parser.log"

MOSCOW = timezone(timedelta(hours=3))  # в России нет перехода на летнее время
REQUEST_TIMEOUT = 30  # секунд ждём ответа от источника
SUMMARY_MAX_LENGTH = 300  # длинные описания обрезаем, чтобы таблица оставалась компактной
USER_AGENT = "crypto-news-parser/1.0"

# Лента бывает двух форматов: RSS (теги без приставки) и Atom (теги с этой приставкой)
ATOM = "{http://www.w3.org/2005/Atom}"
DUBLIN_CORE = "{http://purl.org/dc/elements/1.1/}"

log = logging.getLogger("news_parser")


def load_sources():
    return json.loads(SOURCES_FILE.read_text(encoding="utf-8"))


def clean_text(text):
    """Убирает из текста HTML-теги, спецсимволы и лишние пробелы."""
    text = re.sub(r"<[^>]+>", " ", text or "")
    return " ".join(html.unescape(text).split())


def shorten(text):
    if len(text) <= SUMMARY_MAX_LENGTH:
        return text
    return text[:SUMMARY_MAX_LENGTH].rsplit(" ", 1)[0] + "…"


def parse_date(text):
    """Переводит дату из ленты в московское время. Если дату не понять, вернёт None."""
    try:
        date = parsedate_to_datetime(text)  # формат RSS: Thu, 05 Nov 2026 05:47:01 +0000
    except (TypeError, ValueError):
        try:
            date = datetime.fromisoformat(text.replace("Z", "+00:00"))  # формат Atom
        except ValueError:
            return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return date.astimezone(MOSCOW)


def first_text(item, *tags):
    """Возвращает текст первого непустого поля из перечисленных.

    findall смотрит только на прямые поля новости. Это важно: в лентах бывают
    вложенные блоки со своими ссылками (например, «связанные статьи» у РБК).
    """
    for tag in tags:
        for field in item.findall(tag):
            text = "".join(field.itertext()).strip()
            if text:
                return text
    return ""


def find_url(item):
    url = first_text(item, "link")  # в RSS ссылка лежит внутри тега
    if url:
        return url
    for link in item.findall(f"{ATOM}link"):  # в Atom ссылка лежит в атрибуте href
        if link.get("rel", "alternate") == "alternate" and link.get("href"):
            return link.get("href").strip()
    return ""


def fetch_feed(url):
    """Скачивает ленту ровно один раз и разбирает её. При проблеме бросает ошибку."""
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    try:
        root = ET.fromstring(response.content.strip())
    except ET.ParseError as error:
        raise ValueError(f"ответ не похож на RSS-ленту ({error})") from error
    items = list(root.iter("item")) + list(root.iter(f"{ATOM}entry"))
    if not items:
        raise ValueError("в ответе нет записей: возможно, это не RSS-лента")
    return items


def collect_from_source(source):
    """Возвращает новости одного источника в виде списка словарей."""
    items = fetch_feed(source["url"])
    news = []
    for item in items:
        title = clean_text(first_text(item, "title", f"{ATOM}title"))
        url = canonicalize_url(find_url(item))
        if not title or not url:
            continue

        full_summary = clean_text(first_text(item, "description", f"{ATOM}summary", f"{ATOM}content"))
        date = parse_date(first_text(item, "pubDate", f"{ATOM}published", f"{ATOM}updated", f"{DUBLIN_CORE}date"))
        if date is None:
            log.warning("%s: нет даты у новости %s", source["name"], url)
        news.append({
            "source": source["name"],
            "source_type": source["source_type"],
            "market": source["market"],
            "title": title,
            "url": url,
            "date": date,  # настоящая дата нужна для сортировки
            "full_summary": full_summary,
        })
    return news


def remove_duplicates(news):
    unique = {}
    for item in news:
        unique.setdefault(item["url"], item)  # оставляем первую новость с этой ссылкой
    return list(unique.values())


def sort_newest_first(news):
    oldest_possible = datetime.min.replace(tzinfo=MOSCOW)
    return sorted(news, key=lambda item: item["date"] or oldest_possible, reverse=True)


def format_date(date):
    return date.strftime("%Y-%m-%d %H:%M") if date else ""


def print_report(news, sources, errors, duplicates):
    print(f"\nВсего новостей: {len(news)} (убрано дублей: {duplicates})")

    print("\nПо источникам:")
    by_source = Counter(item["source"] for item in news)
    for source in sources:
        name = source.get("name", "?")
        status = "ОШИБКА" if name in errors else by_source[name]
        print(f"  {name}: {status}")

    print("\nПо рынкам:")
    for market, count in Counter(item["market"] for item in news).most_common():
        print(f"  {market}: {count}")

    print("\nИсточники с ошибками:")
    if not errors:
        print("  нет")
    for name, error in errors.items():
        print(f"  {name}: {error}")

    print("\nПервые 10 новостей:")
    for item in news[:10]:
        print(f"  {item['source']} | {item['market']} | {item['source_type']} | "
              f"{format_date(item['date'])} | {item['title']}")


def print_summary(sources, errors):
    """Печатает последней строкой отчёта, сколько источников ответили и сколько упали."""
    summary = f"Итог: ответили {len(sources) - len(errors)} из {len(sources)} источников, упали {len(errors)}"
    if errors:
        summary += f" ({', '.join(errors)})"
    log.info(summary)
    print(f"\n{summary}")


def main():
    logging.basicConfig(
        filename=LOG_FILE,
        encoding="utf-8",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    sources = load_sources()
    initialize_database()

    # On first run, preserve the current CSV snapshot before new feeds are collected.
    if not get_news() and OUTPUT_FILE.exists():
        try:
            import_csv()
        except (OSError, ValueError) as error:
            log.error("Не удалось перенести news.csv в SQLite: %s", error)
            print(f"Не удалось перенести news.csv в SQLite: {error}")
            return 1

    started_at = utc_now()
    all_news = []
    errors = {}
    for source in sources:
        name = source.get("name", "?")
        try:
            items = collect_from_source(source)
        except Exception as error:  # один сломанный источник не должен остановить остальные
            errors[name] = f"{type(error).__name__}: {error}"
            log.error("%s: %s", name, errors[name])
            continue
        log.info("%s: собрано %d", name, len(items))
        all_news.extend(items)

    if not all_news:
        # Старый файл не затираем: пустой результат почти всегда значит проблему с сетью
        log.error("Не собрано ни одной новости, news.csv не изменён")
        print("Не собрано ни одной новости, news.csv не изменён. Подробности в parser.log")
        print_report([], sources, errors, 0)
        print_summary(sources, errors)
        return 1

    unique_news = sort_newest_first(remove_duplicates(all_news))
    recompute_classification()
    articles = []
    for item in unique_news:
        published = item["date"].astimezone(timezone.utc).isoformat(timespec="seconds") if item["date"] else None
        articles.append({**item, "published_at_utc": published})
    added, updated = upsert_articles(articles, seen_at=started_at)
    record_run(started_at, len(sources) - len(errors), errors)
    total = export_csv()
    stored_news = [{
        "source": row["source"], "source_type": row["source_type"], "market": row["market"],
        "title": row["title"], "date": datetime.fromisoformat(row["published_at_utc"]).astimezone(MOSCOW)
                 if row["published_at_utc"] else None,
    } for row in get_news()]
    print_report(sort_newest_first(stored_news), sources, errors, len(all_news) - len(unique_news))
    print(f"\nДобавлено: {added}; обновлено: {updated}; всего в базе: {total}")
    print(f"Результат выгружен в {OUTPUT_FILE.name}")
    print_summary(sources, errors)
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
