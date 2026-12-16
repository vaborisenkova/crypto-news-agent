"""Recalculate relevance and topic labels without downloading RSS feeds."""

from storage import DB_FILE, initialize_database, recompute_classification, export_csv


def main():
    if not DB_FILE.exists():
        raise SystemExit("Сначала запустите .venv/bin/python migrate_news.py")
    initialize_database()
    recompute_classification()
    count = export_csv()
    print(f"Пересчитаны релевантность и темы для {count} новостей; news.csv обновлён.")


if __name__ == "__main__":
    main()
