import sqlite3
import pytest
from openpyxl import Workbook
from garden_nursery_manager.services.position_import import import_positions
from tests.helpers import full_database as database

HEADER = ["№", "Исходное название", "Растение", "Категория", "Форма поставки", "Цена, ₽", "Статус позиции"]


def workbook(path, rows, sheet="Позиции", header=HEADER):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(header)
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path


def test_import_adds_positions_species_and_exact_prices(tmp_path):
    conn = database(tmp_path)
    path = workbook(tmp_path / "p.xlsx", [
        [1, "Мята Дайкири", "Мята Дайкири", "Мята", "р9", 650.5, "уточнить"],
        [2, "Мята Дайкири 2л", "Мята Дайкири", "Мята", "2 л", 1000, "в наличии"],
        [3, "Пион Ballerina", "Пион Ballerina", "Пион", "корень 3–5 почек", None, "странный статус"],
        [None, None, None, None, None, None, None],
    ])
    result = import_positions(conn, path)
    assert result == {"added": 3, "skipped": 0, "no_price": 1, "errors": [], "priority": 0, "conflicts": []}
    assert conn.execute("SELECT COUNT(*) FROM species").fetchone()[0] == 2
    row = conn.execute("SELECT * FROM plants WHERE name='Мята Дайкири'").fetchone()
    assert (row["pot"], row["price"], row["price_kop"], row["qty"], row["status"]) == ("р9", 650.5, 65050, 0, "уточнить")
    assert conn.execute("SELECT status FROM plants WHERE name='Мята Дайкири 2л'").fetchone()[0] == "в наличии"
    assert conn.execute("SELECT status FROM plants WHERE name='Пион Ballerina'").fetchone()[0] == "уточнить"
    assert conn.execute("SELECT name FROM species WHERE id=?", (row["species_id"],)).fetchone()[0] == "Мята Дайкири"
    conn.close()


def test_repeat_import_skips_existing_including_archived_and_other_case(tmp_path):
    conn = database(tmp_path)
    rows = [[1, "Мята Мама", "Мята Мама", "Мята", "р9", 550, "уточнить"]]
    path = workbook(tmp_path / "p.xlsx", rows)
    assert import_positions(conn, path)["added"] == 1
    conn.execute("UPDATE plants SET is_archived=1 WHERE name='Мята Мама'")
    again = workbook(tmp_path / "again.xlsx", [[1, "МЯТА МАМА", "Мята Мама", "Мята", "р9", 999, "в наличии"],
                                                [2, "Мята Мама", "Мята Мама", "Мята", "2 л", 900, "уточнить"]])
    result = import_positions(conn, again)
    assert (result["added"], result["skipped"]) == (1, 1)
    assert conn.execute("SELECT price FROM plants WHERE name='Мята Мама' AND pot='р9'").fetchone()[0] == 550
    conn.close()


def test_invalid_rows_are_reported_and_valid_rows_still_import(tmp_path):
    conn = database(tmp_path)
    path = workbook(tmp_path / "p.xlsx", [
        [1, "", "X", "Мята", "р9", 100, "уточнить"],
        [2, "Мята Плохая цена", "Мята Плохая цена", "Мята", "р9", "дорого", "уточнить"],
        [3, "Мята Отрицательная", "Мята Отрицательная", "Мята", "р9", -5, "уточнить"],
        [4, "Мята Хорошая", "Мята Хорошая", "Мята", "р9", "1 250,50", "уточнить"],
    ])
    result = import_positions(conn, path)
    assert result["added"] == 1 and len(result["errors"]) == 3
    assert conn.execute("SELECT price_kop FROM plants WHERE name='Мята Хорошая'").fetchone()[0] == 125050
    conn.close()


def test_wrong_file_is_rejected_without_changes(tmp_path):
    conn = database(tmp_path)
    with pytest.raises(ValueError, match="нет листа"):
        import_positions(conn, workbook(tmp_path / "a.xlsx", [], sheet="Другой"))
    with pytest.raises(ValueError, match="нет столбцов"):
        import_positions(conn, workbook(tmp_path / "b.xlsx", [], header=["Название"]))
    with pytest.raises(ValueError, match="xlsx"):
        import_positions(conn, tmp_path / "c.csv")
    assert conn.execute("SELECT COUNT(*) FROM plants").fetchone()[0] == 1
    conn.close()


def test_import_does_not_commit_callers_transaction(tmp_path):
    conn = database(tmp_path)
    conn.execute("INSERT INTO plants(name) VALUES('Открытая транзакция')")
    assert conn.in_transaction
    import_positions(conn, workbook(tmp_path / "p.xlsx", [[1, "Мята А", "Мята А", "Мята", "р9", 1, "уточнить"]]))
    assert conn.in_transaction
    conn.rollback()
    assert conn.execute("SELECT COUNT(*) FROM plants WHERE name IN ('Открытая транзакция','Мята А')").fetchone()[0] == 0
    conn.close()


def test_duplicate_rows_inside_file_are_added_once(tmp_path):
    conn = database(tmp_path)
    row = [1, "Пион Lemon Chiffon (США)", "Пион Lemon Chiffon", "Пион", "корень 3–5 почек", 3000, "уточнить"]
    result = import_positions(conn, workbook(tmp_path / "p.xlsx", [row, [2, *row[1:]]]))
    assert (result["added"], result["skipped"]) == (1, 1)
    conn.close()


def test_priority_column_marks_species_for_passport_even_for_existing_cards(tmp_path):
    conn = database(tmp_path)
    header = HEADER + ["Паспорт (приоритет)"]
    rows = [[1, "Мята Мама", "Мята Мама", "Мята", "р9", 550, "уточнить", "да"],
            [2, "Мята Аврора", "Мята Аврора", "Мята", "р9", 650, "уточнить", ""]]
    first = import_positions(conn, workbook(tmp_path / "a.xlsx", rows, header=header))
    assert first["priority"] == 1
    flags = dict(conn.execute("SELECT name, passport_priority FROM species").fetchall())
    assert flags == {"Мята Мама": 1, "Мята Аврора": 0}
    rows[1][7] = "да"  # повторный импорт: карточки уже есть, но приоритет проставляется
    again = import_positions(conn, workbook(tmp_path / "b.xlsx", rows, header=header))
    assert (again["added"], again["skipped"], again["priority"]) == (0, 2, 1)
    assert conn.execute("SELECT SUM(passport_priority) FROM species").fetchone()[0] == 2
    conn.close()


def test_same_species_and_equivalent_form_with_different_metadata_is_reported(tmp_path):
    conn = database(tmp_path)
    path = workbook(tmp_path / "p.xlsx", [
        [1, "Мята А", "Мята А", "Мята", "2л", 500, "в наличии"],
        [2, "Мята А (другая запись)", " МЯТА  А ", "Другое", "2 Л", 600, "в наличии"],
        [3, "Мята А р9", "Мята А", "Мята", "P9", 350, "в наличии"],
    ])
    result = import_positions(conn, path)
    assert (result["added"], result["skipped"]) == (2, 1)
    assert len(result["conflicts"]) == 1
    assert "категория" in result["conflicts"][0] and "цена" in result["conflicts"][0]
    assert conn.execute("SELECT COUNT(*) FROM species").fetchone()[0] == 1
    assert conn.execute("SELECT price_kop,category FROM plants WHERE name='Мята А'").fetchone()[:] == (50000, "Мята")
    repeat = import_positions(conn, path)
    assert (repeat["added"], repeat["skipped"]) == (0, 3)
    conn.close()
