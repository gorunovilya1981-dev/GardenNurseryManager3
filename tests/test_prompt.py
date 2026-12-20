import pytest
from garden_nursery_manager.domain import DEFAULT_CONTACT, DEFAULT_STYLE
from garden_nursery_manager.services.content_settings import load_content_settings, save_content_settings
from garden_nursery_manager.services.passport_service import save_passport
from garden_nursery_manager.services.position_service import get_or_create_species
from garden_nursery_manager.services.prompt_builder import build_prompt
from tests.helpers import full_database as database

SETTINGS = {"contact": "@shop", "style": "Тёплый тон.", "examples": ""}


def position(conn, name="Мята Мама", status="в наличии", price_kop=65000, qty=5, species="Мята Мама", verified=True):
    sid = get_or_create_species(conn, species, "Мята")
    conn.execute("INSERT INTO plants(name,pot,qty,price,price_kop,status,species_id) VALUES(?,?,?,?,?,?,?)",
                 (name, "р9", qty, price_kop / 100, price_kop, status, sid))
    conn.commit()
    if verified:
        save_passport(conn, sid, {"aroma_taste": "сладкий мятный вкус", "usage": "для чая", "hardiness": "зимует без укрытия"}, True)
    return conn.execute("SELECT id FROM plants WHERE name=?", (name,)).fetchone()[0]


def test_sales_prompt_contains_only_given_facts_and_rules(tmp_path):
    conn = database(tmp_path)
    pid = position(conn)
    text = build_prompt(conn, "sales", [pid], topic="Весенний завоз", settings=SETTINGS)
    for expected in ("Позиция: Мята Мама", "Форма поставки: р9", "Цена: 650 ₽ за штуку.", "Доступно сейчас: 5 шт.",
                     "Аромат и вкус: сладкий мятный вкус", "Применение: для чая", "заказ — в личные сообщения @shop",
                     "Весенний завоз", "Тёплый тон.", "Ничего не придумывай", "Верни только текст публикации"):
        assert expected in text, expected
    assert "Размер" not in text and "Высота:" not in text  # пустые поля паспорта не попадают
    conn.close()


def test_status_rules_for_sales(tmp_path):
    conn = database(tmp_path)
    restoring = position(conn, "Мята А", "восстанавливается", species="Мята А")
    expected = position(conn, "Мята Б", "ожидается", species="Мята Б")
    unknown = position(conn, "Мята В", "уточнить", species="Мята В")
    lost = position(conn, "Мята Г", "утрачена", species="Мята Г")
    restoring_prompt = build_prompt(conn, "sales", [restoring], settings=SETTINGS)
    assert "Сроки возвращения не называй" in restoring_prompt and "скоро вернётся" not in restoring_prompt
    assert "ожидается" in build_prompt(conn, "sales", [expected], settings=SETTINGS) and "Доступно сейчас" not in build_prompt(conn, "sales", [expected], settings=SETTINGS)
    assert "не утверждай, что растение есть в наличии" in build_prompt(conn, "sales", [unknown], settings=SETTINGS)
    with pytest.raises(ValueError, match="утрачена"):
        build_prompt(conn, "sales", [lost], settings=SETTINGS)
    conn.close()


def test_missing_price_stock_and_passport_are_handled_explicitly(tmp_path):
    conn = database(tmp_path)
    pid = position(conn, price_kop=0, qty=0, verified=False)
    text = build_prompt(conn, "sales", [pid], settings=SETTINGS)
    assert "Цена не указана: цену не называй." in text
    assert "0 шт. (не обещай наличие)" in text
    assert "Не призывай оформлять заказ" in text
    assert "Проверенного паспорта сорта нет" in text and "Аромат и вкус:" not in text
    conn.execute("UPDATE plants SET qty=5, qty_reserved=3 WHERE id=?", (pid,))
    assert "Доступно сейчас: 2 шт." in build_prompt(conn, "sales", [pid], settings=SETTINGS)
    conn.close()


def test_unverified_passport_is_never_used(tmp_path):
    conn = database(tmp_path)
    pid = position(conn)
    sid = conn.execute("SELECT species_id FROM plants WHERE id=?", (pid,)).fetchone()[0]
    save_passport(conn, sid, {"aroma_taste": "сладкий мятный вкус", "usage": "для чая"}, verified=False)
    text = build_prompt(conn, "sales", [pid], settings=SETTINGS)
    assert "сладкий мятный вкус" not in text and "Проверенного паспорта сорта нет" in text
    with pytest.raises(ValueError, match="проверенный паспорт"):
        build_prompt(conn, "useful", [pid], settings=SETTINGS)
    conn.close()


def test_useful_prompt_has_passport_but_no_price_and_asks_a_question(tmp_path):
    conn = database(tmp_path)
    pid = position(conn)
    text = build_prompt(conn, "useful", [pid], settings=SETTINGS)
    assert "зимует без укрытия" in text and "Цена" not in text and "Статус" not in text
    assert "Закончи вопросом к подписчикам." in text and "личные сообщения" not in text
    conn.close()


def test_personal_prompt_needs_topic_and_has_no_sales_facts(tmp_path):
    conn = database(tmp_path)
    with pytest.raises(ValueError, match="опишите"):
        build_prompt(conn, "personal", [], settings=SETTINGS)
    text = build_prompt(conn, "personal", [], topic="Сушу мяту на зиму", settings=SETTINGS)
    assert "Сушу мяту на зиму" in text and "ФАКТЫ" not in text and "Продаж и цен в ней нет" in text
    conn.close()


def test_validation_of_kind_plants_and_limits(tmp_path):
    conn = database(tmp_path)
    with pytest.raises(ValueError, match="тип"):
        build_prompt(conn, "ads", settings=SETTINGS)
    with pytest.raises(ValueError, match="хотя бы одну"):
        build_prompt(conn, "sales", [], settings=SETTINGS)
    with pytest.raises(ValueError, match="не найдена"):
        build_prompt(conn, "sales", [404], settings=SETTINGS)
    conn.execute("INSERT INTO plants(name,is_archived) VALUES('архив',1)")
    with pytest.raises(ValueError, match="архив"):
        build_prompt(conn, "sales", [2], settings=SETTINGS)
    with pytest.raises(ValueError, match="не больше"):
        build_prompt(conn, "sales", list(range(1, 13)), settings=SETTINGS)
    conn.close()


def test_examples_and_missing_contact_and_default_settings(tmp_path):
    conn = database(tmp_path)
    pid = position(conn)
    text = build_prompt(conn, "sales", [pid], settings={"contact": "", "style": "", "examples": "Пример: всем привет"})
    assert "Пример: всем привет" in text and "только для стиля" in text
    assert "Закончи коротким призывом написать в личные сообщения." in text
    defaults = load_content_settings(conn)
    assert defaults["contact"] == DEFAULT_CONTACT and defaults["style"] == DEFAULT_STYLE and defaults["examples"] == ""
    save_content_settings(conn, " @mine ", "Мой стиль", "Мои примеры")
    assert load_content_settings(conn) == {"contact": "@mine", "style": "Мой стиль", "examples": "Мои примеры"}
    conn.close()


def test_passport_height_does_not_use_catalog_height(tmp_path):
    conn = database(tmp_path)
    pid = position(conn)
    conn.execute("UPDATE plants SET height='999 см' WHERE id=?", (pid,))
    sid = conn.execute("SELECT species_id FROM plants WHERE id=?", (pid,)).fetchone()[0]
    save_passport(conn, sid, {"aroma_taste": "мята", "usage": "чай", "height": "20 см"}, True)
    prompt=build_prompt(conn, "useful", [pid])
    assert "Высота: 20 см" in prompt and "999 см" not in prompt
    save_passport(conn, sid, {"aroma_taste": "мята", "usage": "чай", "height": ""}, True)
    prompt=build_prompt(conn, "useful", [pid])
    assert "Высота:" not in prompt and "999 см" not in prompt
    conn.close()
