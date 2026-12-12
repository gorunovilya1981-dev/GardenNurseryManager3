"""Простая модель таблицы на основе QAbstractTableModel."""
from PySide6.QtCore import QAbstractTableModel, Qt, QModelIndex
class RecordsModel(QAbstractTableModel):
    """Отображает набор словарей без копирования логики в представление."""
    def __init__(self, headers, rows=None, parent=None):
        super().__init__(parent); self.headers=list(headers); self.rows=[dict(row) for row in (rows or [])]
    def rowCount(self, parent=QModelIndex()): return 0 if parent.isValid() else len(self.rows)
    def columnCount(self, parent=QModelIndex()): return 0 if parent.isValid() else len(self.headers)
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)): return None
        if role == Qt.ItemDataRole.DisplayRole:
            value=self.rows[index.row()].get(self.headers[index.column()][0], "")
            return "" if value is None else str(value)
        if role == Qt.ItemDataRole.UserRole: return self.rows[index.row()].get("id")
        return None
    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole: return None
        return self.headers[section][1] if orientation == Qt.Orientation.Horizontal and section < len(self.headers) else section+1
    def set_rows(self, rows):
        self.beginResetModel(); self.rows=[dict(row) for row in rows]; self.endResetModel()
