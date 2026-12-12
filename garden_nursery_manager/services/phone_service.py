"""Нормализация российских телефонных номеров."""
import re

def normalize_phone(phone: str) -> str | None:
    """Возвращает +7XXXXXXXXXX для российского номера, иначе None."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    if len(digits) == 11 and digits[0] == "7":
        return "+" + digits
    return None
