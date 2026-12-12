"""Точные денежные операции в копейках."""
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")
def to_decimal(value: object) -> Decimal:
    """Безопасно преобразует число в Decimal через строковое представление."""
    return Decimal(str(value or 0))
def to_kopecks(rubles: object) -> int:
    """Переводит рубли в целые копейки с округлением HALF_UP."""
    return int((to_decimal(rubles) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
def from_kopecks(kopecks: int) -> Decimal:
    """Возвращает сумму в рублях."""
    return (Decimal(int(kopecks)) / 100).quantize(CENT)
def rub(value: object) -> str:
    """Форматирует рублёвую сумму для интерфейса."""
    amount = to_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
    return f"{amount:,.2f} ₽".replace(",", " ")
