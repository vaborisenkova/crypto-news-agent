"""Build a public static snapshot containing only relevant news."""

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from build_page import PAGE
from storage import BASE_DIR, get_last_successful_run, get_news

OUTPUT_DIR = BASE_DIR / "publish-site"
OUTPUT_FILE = OUTPUT_DIR / "index.html"
MOSCOW = ZoneInfo("Europe/Moscow")


def main():
    rows = [row for row in get_news() if row["is_relevant"]]
    payload = []
    for row in rows:
        published = row["published_at_utc"]
        filter_date = published or row["first_seen_at"]
        payload.append({
            "source": row["source"],
            "source_type": row["source_type"],
            "market": row["market"],
            "title": row["title"],
            "url": row["url"],
            "published_at": datetime.fromisoformat(published).astimezone(MOSCOW).isoformat()
                if published else None,
            "date_for_filter": filter_date,
            "summary": row["full_summary"][:300],
            "is_relevant": True,
            "topics": json.loads(row["topics"] or "[]"),
        })

    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    page = (PAGE.replace("__NEWS_DATA__", data)
            .replace("__BUILT_AT__", json.dumps(datetime.now(timezone.utc).isoformat(timespec="seconds")))
            .replace("__LAST_RUN__", json.dumps(get_last_successful_run())))
    page = page.replace(
        '<label class="check"><input id="show-irrelevant" type="checkbox"> Показать нерелевантные</label>',
        '<input id="show-irrelevant" type="checkbox" hidden>',
    )
    page = page.replace(
        '<p class="updated">Страница собрана:',
        '<p class="updated">Публичный снимок: только релевантные новости; обновляется после повторной публикации.</p>\n'
        '<p class="updated">Страница собрана:',
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=OUTPUT_DIR,
            prefix=".index-", suffix=".html.tmp", delete=False,
        ) as file:
            temporary_path = file.name
            file.write(page)
        os.replace(temporary_path, OUTPUT_FILE)
        temporary_path = None
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)

    print(f"Готово: {OUTPUT_FILE.relative_to(BASE_DIR)}, релевантных новостей: {len(rows)}")


if __name__ == "__main__":
    main()
