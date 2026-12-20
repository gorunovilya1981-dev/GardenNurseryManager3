"""Безопасное представление текстовых ячеек CSV."""

def csv_safe_cell(value):
    """Защищает текстовые ячейки CSV от выполнения формул в табличных редакторах."""
    if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
