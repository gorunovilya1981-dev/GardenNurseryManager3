"""Расчёт скидок и распределение копеек между строками."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from .money_service import to_decimal

@dataclass(frozen=True)
class LineTotal:
    gross_kop: int
    line_discount_kop: int
    net_kop: int
    allocated_order_discount_kop: int = 0
    total_kop: int = 0

def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def discount_amount(base_kop: int, kind: str | None, value: object, max_percent: Decimal = Decimal("50")) -> int:
    """Возвращает скидку в копейках, не превышающую базовую сумму."""
    if base_kop < 0:
        raise ValueError("Сумма не может быть отрицательной")
    if kind in (None, "", "none"):
        return 0
    amount = to_decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError("Скидка не может быть отрицательной")
    if kind == "percent":
        if amount > max_percent:
            raise ValueError(f"Скидка не может превышать {max_percent}%")
        result = _round(Decimal(base_kop) * amount / 100)
    elif kind == "fixed":
        result = _round(amount * 100)
    else:
        raise ValueError("Неизвестный тип скидки")
    return min(base_kop, result)

def calculate_order(lines: list[dict], order_discount_type: str | None = None,
                    order_discount_value: object = 0, delivery_kop: int = 0,
                    max_percent: Decimal = Decimal("50")) -> dict:
    """Считает позиции, общую скидку и пропорциональное распределение."""
    if delivery_kop < 0:
        raise ValueError("Стоимость доставки не может быть отрицательной")
    calculated: list[LineTotal] = []
    for line in lines:
        qty = to_decimal(line["qty"])
        if not qty.is_finite() or qty <= 0:
            raise ValueError("Количество должно быть больше нуля")
        unit = int(line["unit_price_kop"])
        gross = _round(qty * unit)
        disc = discount_amount(gross, line.get("discount_type"), line.get("discount_value", 0), max_percent)
        calculated.append(LineTotal(gross, disc, gross-disc))
    subtotal = sum(x.net_kop for x in calculated)
    order_disc = discount_amount(subtotal, order_discount_type, order_discount_value, max_percent)
    weights = [x.net_kop for x in calculated]
    allocations = [0] * len(weights)
    if subtotal and order_disc:
        # Largest remainder allocation preserves the exact total in kopecks.
        shares = [divmod(order_disc * weight, subtotal) for weight in weights]
        allocations = [part for part, _ in shares]
        remaining = order_disc - sum(allocations)
        ranked = sorted(range(len(weights)), key=lambda idx: shares[idx][1], reverse=True)
        for idx in ranked[:remaining]:
            allocations[idx] += 1
    result_lines = []
    for item, allocated in zip(calculated, allocations):
        result_lines.append({"line_gross_kop": item.gross_kop,
          "line_discount_kop": item.line_discount_kop, "line_net_kop": item.net_kop,
          "allocated_order_discount_kop": allocated,
          "total_kop": item.net_kop-allocated})
    gross_total = sum(x.gross_kop for x in calculated)
    line_disc_total = sum(x.line_discount_kop for x in calculated)
    total = subtotal-order_disc+delivery_kop
    return {"lines": result_lines, "subtotal_gross_kop": gross_total,
      "line_discount_total_kop": line_disc_total, "subtotal_net_kop": subtotal,
      "order_discount_kop": order_disc, "delivery_cost_kop": delivery_kop,
      "total_kop": max(0, total)}
