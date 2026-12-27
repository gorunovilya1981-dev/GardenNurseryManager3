"""Сборка запроса к ИИ-сервису: правила стиля, проверенные факты и ограничения.

Приложение само текст не генерирует: запрос копируется, владелец вставляет его в любой доступный
ИИ-сервис, а ответ возвращает в черновик. Поэтому всё, что ИИ может утверждать, перечислено в запросе.
"""
import sqlite3
from ..domain import PASSPORT_FIELDS, POST_KINDS
from .money_service import from_kopecks

MAX_PLANTS = 10
LENGTH = {"sales": 700, "useful": 900, "personal": 700}

STATUS_RULES = {
    "в наличии": "Позиция в продаже: предлагай заказать только при положительном доступном остатке.",
    "восстанавливается": "Сорт восстанавливается в объёме. Предложи записаться заранее. Сроки возвращения не называй.",
    "ожидается": "Это новинка из другого питомника, она ожидается. Предложи записаться заранее. Сроки поступления не называй.",
    "уточнить": "Статус не определён: не утверждай, что растение есть в наличии, и не призывай покупать.",
}


def _plants(conn: sqlite3.Connection, plant_ids) -> list[sqlite3.Row]:
    ids = list(dict.fromkeys(int(i) for i in plant_ids))
    if len(ids) > MAX_PLANTS:
        raise ValueError(f"В одной публикации не больше {MAX_PLANTS} позиций")
    rows = []
    for plant_id in ids:
        row = conn.execute(
            "SELECT p.*,s.name species_name,s.passport_verified,"
            + ",".join(f"s.{key} AS passport_{key}" for key, _ in PASSPORT_FIELDS) + " "
            "FROM plants p LEFT JOIN species s ON s.id=p.species_id WHERE p.id=? AND p.is_archived=0", (plant_id,)).fetchone()
        if row is None:
            raise ValueError("Позиция не найдена или находится в архиве")
        rows.append(row)
    return rows


def _passport_lines(row) -> list[str]:
    if not row["passport_verified"]:
        return []
    return [f"- {label}: {row['passport_' + key].strip()}" for key, label in PASSPORT_FIELDS if (row["passport_" + key] or "").strip()]


def _facts(kind: str, rows) -> str:
    blocks = []
    for row in rows:
        lines = [f"Позиция: {row['name']}"]
        if row["pot"]:
            lines.append(f"Форма поставки: {row['pot']}")
        if kind == "sales":
            status = row["status"] or "уточнить"
            lines.append(f"Статус: {status}. {STATUS_RULES.get(status, STATUS_RULES['уточнить'])}")
            price_kop = int(row["price_kop"] or 0)
            price = format(from_kopecks(price_kop), "f").rstrip("0").rstrip(".")
            lines.append(f"Цена: {price} ₽ за штуку." if price_kop > 0 else "Цена не указана: цену не называй.")
            if status == "в наличии":
                available = int(row["qty"] or 0) - int(row["qty_reserved"] or 0)
                lines.append("Доступно сейчас: " + (f"{available} шт." if available > 0 else "0 шт. (не обещай наличие)"))
        passport = _passport_lines(row)
        if passport:
            lines.append("Проверенный паспорт сорта:")
            lines.extend(passport)
        else:
            lines.append("Проверенного паспорта сорта нет: никаких характеристик (вкус, аромат, высота, зимостойкость, происхождение) не добавляй.")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def position_facts(conn: sqlite3.Connection, plant_id: int) -> str:
    """Форма и проверенные сведения без цен для текстов библиотеки."""
    return _facts("useful", _plants(conn, [plant_id]))


def build_prompt(conn: sqlite3.Connection, kind: str, plant_ids=(), topic: str = "", settings: dict | None = None) -> str:
    """Возвращает готовый запрос. Бросает ValueError, если публикацию такого типа создавать нельзя."""
    if kind not in POST_KINDS:
        raise ValueError("Неизвестный тип публикации")
    settings = settings or {}
    rows = _plants(conn, plant_ids)
    topic = (topic or "").strip()
    if kind == "sales":
        if not rows:
            raise ValueError("Для продажной публикации выберите хотя бы одну позицию")
        lost = [row["name"] for row in rows if row["status"] == "утрачена"]
        if lost:
            raise ValueError("Позиция утрачена, публикация о продаже не создаётся: " + ", ".join(lost))
    elif kind == "useful":
        if not rows:
            raise ValueError("Для полезной публикации выберите хотя бы одну позицию")
        if not any(row["passport_verified"] for row in rows):
            raise ValueError("Для полезной публикации нужен проверенный паспорт сорта")
    elif not topic:
        raise ValueError("Для личной публикации опишите, что происходит в саду: факты я не придумываю")

    task = {
        "sales": "Напиши продажную публикацию для соцсетей питомника растений о позициях из блока «Факты».",
        "useful": "Напиши полезную публикацию для соцсетей питомника с одним-двумя практическими советами строго из проверенного паспорта сорта.",
        "personal": "Напиши личную публикацию для соцсетей питомника о том, что описано в теме. Продаж и цен в ней нет.",
    }[kind]
    contact = (settings.get("contact") or "").strip()
    if any(row["status"] == "в наличии" and (row["qty"] or 0) > (row["qty_reserved"] or 0) for row in rows):
        sales_ending = (f"Закончи коротким призывом: заказ — в личные сообщения {contact}." if contact
                        else "Закончи коротким призывом написать в личные сообщения.")
    elif any(row["status"] in ("восстанавливается", "ожидается") for row in rows):
        sales_ending = f"Предложи записаться заранее в личных сообщениях {contact}. Не обещай сроки поступления." if contact else "Предложи записаться заранее в личных сообщениях. Не обещай сроки поступления."
    else:
        sales_ending = "Предложи уточнить сведения в личных сообщениях. Не призывай оформлять заказ."
    ending = {
        "sales": sales_ending,
        "useful": "Закончи вопросом к подписчикам.",
        "personal": "Закончи вопросом к подписчикам.",
    }[kind]
    parts = [task, "", "СТИЛЬ", (settings.get("style") or "").strip() or "Тёплый разговорный тон от первого лица."]
    examples = (settings.get("examples") or "").strip()
    if examples:
        parts += ["", "ПРИМЕРЫ МОИХ ПУБЛИКАЦИЙ (только для стиля, факты из них не бери)", examples]
    if rows:
        parts += ["", "ФАКТЫ (единственный допустимый источник сведений)", _facts(kind, rows)]
    if topic:
        parts += ["", "ТЕМА И КОНТЕКСТ ОТ ВЛАДЕЛЬЦА", topic]
    parts += [
        "", "ОГРАНИЧЕНИЯ",
        "- Используй только факты из блоков выше. Ничего не придумывай: ни цены, ни сроки, ни количество, ни скидки, ни характеристики растений.",
        "- Если сведений о чём-то нет, просто не упоминай это.",
        "- Без хэштегов и без обращения к ИИ.",
        f"- {ending}",
        f"- Длина не больше {LENGTH[kind]} знаков.",
        "- Верни только текст публикации, без пояснений, заголовков и кавычек вокруг текста.",
    ]
    return "\n".join(parts)
