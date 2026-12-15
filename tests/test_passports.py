import pytest
from garden_nursery_manager.services.passport_service import get_passport, list_species, save_passport, set_priority
from garden_nursery_manager.services.position_service import get_or_create_species
from tests.helpers import full_database as database

FULL = {"aroma_taste": "Яркий мятный аромат, сладковатый вкус", "usage": "Чай и десерты", "height": "50 см"}


def test_save_and_read_passport(tmp_path):
    conn = database(tmp_path)
    sid = get_or_create_species(conn, "Мята Мама", "Мята")
    save_passport(conn, sid, FULL | {"care": "  Полив умеренный  "}, verified=True)
    passport = get_passport(conn, sid)
    assert passport["passport_verified"] == 1 and passport["care"] == "Полив умеренный" and passport["hardiness"] == ""
    assert passport["passport_updated_at"]
    conn.close()


def test_verified_needs_aroma_and_usage_and_unknown_species_is_rejected(tmp_path):
    conn = database(tmp_path)
    sid = get_or_create_species(conn, "Мята Аврора")
    with pytest.raises(ValueError, match="Аромат и вкус"):
        save_passport(conn, sid, {"height": "40 см"}, verified=True)
    save_passport(conn, sid, {"height": "40 см"}, verified=False)
    assert get_passport(conn, sid)["passport_verified"] == 0
    with pytest.raises(ValueError, match="не найдено"):
        save_passport(conn, 999, FULL)
    assert get_passport(conn, 999) is None
    conn.close()


def test_editing_without_verification_flag_clears_verified(tmp_path):
    conn = database(tmp_path)
    sid = get_or_create_species(conn, "Мята Мама")
    save_passport(conn, sid, FULL, verified=True)
    save_passport(conn, sid, FULL | {"height": "60 см"}, verified=False)
    assert get_passport(conn, sid)["passport_verified"] == 0
    conn.close()


def test_list_species_counts_positions_filled_fields_and_orders_priority_first(tmp_path):
    conn = database(tmp_path)
    a, b = get_or_create_species(conn, "Мята Аврора"), get_or_create_species(conn, "Мята Мама")
    conn.execute("UPDATE plants SET species_id=? WHERE id=1", (b,))
    conn.execute("INSERT INTO plants(name,species_id,is_archived) VALUES('архивная',?,1)", (b,))
    conn.commit()
    save_passport(conn, b, FULL, verified=True)
    set_priority(conn, a, True)
    rows = list_species(conn)
    assert [r["name"] for r in rows] == ["Мята Аврора", "Мята Мама"]
    mama = rows[1]
    assert (mama["positions"], mama["filled"], mama["passport_verified"]) == (1, 3, 1)
    assert [r["name"] for r in list_species(conn, only_priority=True)] == ["Мята Аврора"]
    assert [r["name"] for r in list_species(conn, query="мам")] == ["Мята Мама"]  # без учёта регистра, в том числе кириллицы
    assert [r["name"] for r in list_species(conn, query="МЯТА")] == ["Мята Аврора", "Мята Мама"]
    conn.close()
