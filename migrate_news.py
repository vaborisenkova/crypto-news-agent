"""One-time/idempotent migration of the existing CSV snapshot into SQLite."""

from storage import export_csv, import_csv, initialize_database, recompute_classification


def main():
    initialize_database()
    added, total = import_csv()
    recompute_classification()
    export_csv()
    print(f"Импорт завершён: добавлено {added}, всего в базе {total}.")
    print("news.csv обновлён выгрузкой из news.db.")


if __name__ == "__main__":
    main()
