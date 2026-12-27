import os,sys,sqlite3,shutil,csv
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from PySide6.QtWidgets import *
from PySide6.QtCore import Qt, QThread
from PySide6.QtGui import QStandardItemModel, QStandardItem
from garden_nursery_manager.db.migrations import migrate
from garden_nursery_manager.db.connection import Database
from garden_nursery_manager.services.secret_store import KeyringSecretStore
from garden_nursery_manager.services.csv_service import csv_safe_cell
from garden_nursery_manager.ui.pages.content_page import ContentPage
from garden_nursery_manager.ui.widgets.plant_library import open_card, catalog_covers
from garden_nursery_manager.ui.pages.customers_page import CustomersPage
from garden_nursery_manager.ui.pages.orders_page import OrdersPage
from garden_nursery_manager.ui.pages.settings_page import SettingsPage
from garden_nursery_manager.services.plant_import import import_plants
from garden_nursery_manager.services.position_import import import_positions
from garden_nursery_manager.services.position_service import ensure_unique_position, position_identity_keys, get_or_create_species, species_name as lookup_species_name
from garden_nursery_manager.services.quick_sale import quick_sale
from garden_nursery_manager.services.source_report import sources_report, sales_summary
from garden_nursery_manager.services.money_service import rub, from_kopecks, weighted_average_cost
from garden_nursery_manager.domain import FORMS, POSITION_STATUSES, SOURCES
from garden_nursery_manager.services.backup_service import create_backup, restore_backup as restore_database

DATA=Path(os.environ.get("LOCALAPPDATA",str(Path.home())))/"GardenNurseryManager"
DBDIR=DATA/"data"; PHOTOS=DATA/"photos"; BACKUPS=DATA/"backups"
SECRET_STORE=KeyringSecretStore()  # токены площадок: диспетчер учётных данных Windows
DB=DBDIR/"nursery.sqlite3"

def money_to_kopecks(value):
    try:
        amount = Decimal(str(value or 0))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Цена должна быть корректным числом") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("Цена не может быть отрицательной или бесконечной")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def initial_stock_quantity(value):
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Начальный остаток должен быть целым неотрицательным числом") from None
    if not quantity.is_finite() or quantity < 0 or quantity != quantity.to_integral_value():
        raise ValueError("Начальный остаток должен быть целым неотрицательным числом")
    return int(quantity)


def backup():
    try:
        return create_backup(DB, BACKUPS, PHOTOS, keep=30)
    except (sqlite3.Error, OSError, ValueError, shutil.Error) as e:
        print("Backup:", e)
        return None

class DBStore:
    def __init__(self):
        DB.parent.mkdir(parents=True,exist_ok=True)
        self.c=sqlite3.connect(DB);self.c.row_factory=sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.executescript("""CREATE TABLE IF NOT EXISTS plants(id INTEGER PRIMARY KEY,sku TEXT UNIQUE,name TEXT NOT NULL,latin TEXT,variety TEXT,category TEXT,height TEXT,age TEXT,pot TEXT,qty INTEGER DEFAULT 0,cost REAL DEFAULT 0,price REAL DEFAULT 0,photo TEXT,notes TEXT);
        CREATE TABLE IF NOT EXISTS moves(id INTEGER PRIMARY KEY,plant_id INTEGER,kind TEXT,qty INTEGER,cost REAL,price REAL,note TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP);""");self.c.commit()
    def plants(self,q=""):
        s="%"+q+"%"
        return self.c.execute("SELECT * FROM plants WHERE is_archived=0 AND (name LIKE ? OR sku LIKE ? OR latin LIKE ? OR category LIKE ?) ORDER BY name",(s,s,s,s)).fetchall()
    def get(self,i):return self.c.execute("SELECT * FROM plants WHERE id=?",(i,)).fetchone()
    def species_of(self,plant):return lookup_species_name(self.c,plant["species_id"]) if plant is not None else ""
    @contextmanager
    def _transaction(self):
        if not self.c.in_transaction:
            with self.c:
                self.c.execute("BEGIN IMMEDIATE")
                yield
            return
        self.c.execute("SAVEPOINT dbstore_write")
        try:
            yield
        except Exception:
            self.c.execute("ROLLBACK TO dbstore_write")
            self.c.execute("RELEASE dbstore_write")
            raise
        else:
            self.c.execute("RELEASE dbstore_write")
    def save(self,d: tuple[str | int | float, ...],i=None,status=None,species=None):
        sku = str(d[0]).strip() or None
        name = str(d[1] or "")
        pot = str(d[7])
        if not name.strip():
            raise ValueError("Укажите название позиции")
        if status is not None and status not in POSITION_STATUSES:
            raise ValueError("Неизвестный статус позиции")
        try:
            with self._transaction():
                plant_id=i
                if not i:
                    ensure_unique_position(self.c, name, pot, species=species)
                if i:
                    current=self.get(i)
                    if current is None:
                        raise ValueError("Растение не найдено")
                    current_species = self.species_of(current)
                    updated_species = current_species if species is None else species
                    if position_identity_keys(current["name"], current["pot"], current_species) != position_identity_keys(name, pot, updated_species):
                        ensure_unique_position(self.c, name, pot, i, updated_species)
                    if initial_stock_quantity(d[8]) != int(current["qty"] or 0):
                        raise ValueError("Изменение остатка выполняется через раздел складских операций")
                    self.c.execute(
                        "UPDATE plants SET sku=?,name=?,latin=?,variety=?,category=?,height=?,age=?,pot=?,price=?,price_kop=?,photo=?,notes=? WHERE id=?",
                        (sku,name,*d[2:7],pot,money_to_kopecks(d[10])/100,money_to_kopecks(d[10]),d[11],d[12],i),
                    )
                else:
                    initial_qty = initial_stock_quantity(d[8])
                    self.c.execute(
                        "INSERT INTO plants(sku,name,latin,variety,category,height,age,pot,qty,cost,price,photo,notes) VALUES(?,?,?,?,?,?,?,?,0,?,?,?,?)",
                        (sku,name,*d[2:7],pot,money_to_kopecks(d[9])/100,money_to_kopecks(d[10])/100,d[11],d[12]),
                    )
                    plant_id = int(self.c.execute("SELECT last_insert_rowid()").fetchone()[0])
                    initial_cost_kop = money_to_kopecks(d[9])
                    initial_price_kop = money_to_kopecks(d[10])
                    self.c.execute("UPDATE plants SET cost_kop=?,price_kop=? WHERE id=?",(initial_cost_kop,initial_price_kop,plant_id))
                    if initial_qty:
                        self.move(
                            plant_id, "OPENING_BALANCE", initial_qty,
                            d[9], d[10], "Начальный остаток при создании карточки",
                        )
                if status is not None:self.c.execute("UPDATE plants SET status=? WHERE id=?",(status,plant_id))
                if species is not None:self.c.execute("UPDATE plants SET species_id=? WHERE id=?",(get_or_create_species(self.c,species,str(d[4]) or None),plant_id))
        except sqlite3.IntegrityError:
            raise ValueError("Артикул уже используется другой карточкой")
    def move(self, i, k: str, n, c, p, note):
        if k not in ("PURCHASE","SALE","WRITE_OFF","OPENING_BALANCE"):
            raise ValueError("Неизвестный тип складской операции")
        try:
            quantity = Decimal(str(n))
            cost_value = Decimal(str(c))
            price_value = Decimal(str(p))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Количество и цены должны быть корректными числами") from None
        if not quantity.is_finite() or quantity <= 0 or quantity != quantity.to_integral_value():
            raise ValueError("Количество должно быть целым положительным числом")
        if not cost_value.is_finite() or cost_value < 0 or not price_value.is_finite() or price_value < 0:
            raise ValueError("Цены не могут быть отрицательными или бесконечными")
        qty = int(quantity)
        cost_kop = int((cost_value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        price_kop = int((price_value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        cost_value = Decimal(cost_kop) / 100
        price_value = Decimal(price_kop) / 100
        if k == "SALE":
            quick_sale(self.c, i, qty, price_kop, note=note or "")
            return
        with self._transaction():
            pl=self.get(i)
            if pl is None:raise ValueError("Растение не найдено в базе")
            if pl["is_archived"]:
                raise ValueError("Позиция находится в архиве")
            current_qty = int(pl["qty"] or 0)
            available=current_qty-int(pl["qty_reserved"] or 0)
            if k=="WRITE_OFF" and qty>available:
                raise ValueError(f"Недостаточно доступного остатка: доступно {available}, требуется {qty}")
            if k=="OPENING_BALANCE":
                previous = self.c.execute("SELECT COUNT(*) FROM moves WHERE plant_id=?",(i,)).fetchone()[0]
                if current_qty or previous:
                    raise ValueError("Начальный остаток можно провести только один раз при создании карточки")
            if k=="PURCHASE":
                new_qty = current_qty + qty
                old_cost_kop = int(pl["cost_kop"] or 0)
                average_cost_kop = weighted_average_cost(current_qty, old_cost_kop, qty, qty * cost_kop)
                self.c.execute(
                    "UPDATE plants SET qty=?,cost=?,cost_kop=? WHERE id=?",
                    (new_qty,average_cost_kop/100,average_cost_kop,i),
                )
            elif k=="OPENING_BALANCE":
                self.c.execute("UPDATE plants SET qty=?,cost=?,cost_kop=? WHERE id=?",(qty,float(cost_value),cost_kop,i))
            else:
                self.c.execute("UPDATE plants SET qty=qty-? WHERE id=?",(qty,i))
            self.c.execute(
                "INSERT INTO moves(plant_id,kind,qty,cost,price,cost_kop,price_kop,note,created_at_utc) VALUES(?,?,?,?,?,?,?,?,?)",
                (i,k,qty,float(cost_value),float(price_value),cost_kop,price_kop,note,datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
    def summary(self):
        inventory = dict(self.c.execute("SELECT COUNT(*) count,SUM(qty) qty,SUM(qty*cost_kop) cost,SUM(qty*price_kop) value FROM plants WHERE is_archived=0").fetchone())
        for key in ("cost", "value"):
            inventory[key] = from_kopecks(int(inventory[key] or 0))
        return inventory | sales_summary(self.c)
    def archive(self,i):
        with self._transaction():
            plant = self.get(i)
            if plant is None:
                raise ValueError("Растение не найдено")
            if int(plant["qty"] or 0) != 0 or int(plant["qty_reserved"] or 0) != 0:
                raise ValueError("Нельзя архивировать растение с остатком или активным резервом")
            self.c.execute("UPDATE plants SET is_archived=1 WHERE id=?",(i,))
    def history(self):
        # LEFT JOIN: история операций сохраняется после архивирования карточки
        return self.c.execute("SELECT moves.*,COALESCE(order_items.name_snapshot,plants.name) name FROM moves LEFT JOIN plants ON plants.id=moves.plant_id LEFT JOIN order_items ON order_items.id=moves.order_item_id ORDER BY moves.id DESC").fetchall()

STYLE="""QMainWindow,QWidget#page{background:#f3f6f2;color:#1b251d}QFrame#side{background:#173f25}QFrame#side QLabel{color:#d5e8d9}QFrame#side QLabel#brand{font-size:15pt;font-weight:bold;color:white}QPushButton#nav{color:white;text-align:left;padding:12px;border:0;border-radius:8px;background:transparent}QPushButton#nav:hover,QPushButton#nav:checked{background:#2d9638;color:white}QLabel#title{font-size:20pt;font-weight:bold;color:#234b2b}QFrame#card{background:white;border:1px solid #dfe8df;border-radius:12px}QLabel#metric{font-size:20pt;font-weight:bold;color:#1f3523}QPushButton{background:#2e963a;color:white;border:0;border-radius:7px;padding:8px 12px;font-weight:bold}QPushButton#secondary{background:#e4eee4;color:#24492b}QPushButton:disabled,QPushButton#secondary:disabled{background:#e0e5e0;color:#58675b}QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QTextEdit{background:white;border:1px solid #d4ded4;border-radius:6px;padding:6px}QTableWidget{background:white;border:1px solid #e0e8e0;gridline-color:#e8eee8}QHeaderView::section{background:#edf3ed;padding:8px;border:0;font-weight:bold}"""

KINDS={"PURCHASE":"Поступление","SALE":"Продажа","RETURN":"Возврат","WRITE_OFF":"Списание","OPENING_BALANCE":"Начальный остаток"}

class PlantForm(QDialog):
    keys=("sku","name","latin","variety","category","height","age","pot")
    labels=("Артикул","Название *","Латинское имя","Сорт","Категория","Высота","Возраст","Форма поставки")
    def __init__(self,parent,plant=None,species=""):
        super().__init__(parent);self.setWindowTitle("Карточка позиции");self.resize(480,620);self.photo=plant["photo"] if plant else "";self.photo_source=None;self.copied_photo=None
        lay=QVBoxLayout(self);form=QFormLayout();lay.addLayout(form);self.ed={}
        for k,l in zip(self.keys,self.labels):
            if k=="pot":
                e=QComboBox();e.setEditable(True);e.addItems(FORMS);e.setCurrentText((plant[k] or "") if plant else "")
            else:e=QLineEdit((plant[k] or "") if plant else "")
            self.ed[k]=e;form.addRow(l,e)
        self.species_edit=QLineEdit(species or "");self.species_edit.setPlaceholderText("общее название для разных форм");form.addRow("Растение",self.species_edit)
        self.status_box=QComboBox();self.status_box.addItems(POSITION_STATUSES);self.status_box.setCurrentText((plant["status"] if plant and plant["status"] else POSITION_STATUSES[0]));form.addRow("Статус позиции",self.status_box)
        self.num={}
        self.qty=QSpinBox();self.qty.setMaximum(1000000);self.qty.setValue(plant["qty"] if plant else 0);self.qty.setEnabled(plant is None);self.num["qty"]=self.qty;form.addRow("Начальный остаток, шт." if plant is None else "Остаток, шт. (изменяется через склад)",self.qty)
        self.cost=QDoubleSpinBox();self.cost.setMaximum(1e9);self.cost.setDecimals(2);self.cost.setValue(plant["cost"] if plant else 0);self.cost.setEnabled(plant is None);self.num["cost"]=self.cost;form.addRow("Начальная себестоимость, ₽" if plant is None else "Средняя себестоимость, ₽",self.cost)
        self.price=QDoubleSpinBox();self.price.setMaximum(1e9);self.price.setDecimals(2);self.price.setValue(plant["price"] if plant else 0);self.num["price"]=self.price;form.addRow("Розница, ₽",self.price)
        self.notes=QTextEdit();self.notes.setFixedHeight(70);self.notes.setPlainText((plant["notes"] or "") if plant else "");form.addRow("Заметки",self.notes)
        row=QHBoxLayout();self.photoLabel=QLabel(Path(self.photo).name if self.photo else "Фото не выбрано");row.addWidget(self.photoLabel);b=QPushButton("Фото…");b.clicked.connect(self.pick);row.addWidget(b);lay.addLayout(row)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);lay.addWidget(buttons)
    def pick(self):
        f,_=QFileDialog.getOpenFileName(self,"Выберите фото","","Images (*.jpg *.png *.jpeg *.webp)")
        if f:
            self.photo_source = Path(f)
            self.photoLabel.setText(self.photo_source.name)
    def data(self) -> tuple[str | int | float, ...]:
        if self.photo_source is not None:
            destination = PHOTOS / (
                datetime.now().strftime("%Y%m%d_%H%M%S_%f_") + self.photo_source.name
            )
            self.copied_photo = destination
            shutil.copy2(self.photo_source, destination)
            self.photo = str(destination)
            self.photo_source = None
        values: list[str | int | float] = [
            self.field(k) for k in self.keys
        ]
        values.extend([
            self.num["qty"].value(),
            self.num["cost"].value(),
            self.num["price"].value(),
            self.photo,
            self.notes.toPlainText(),
        ])
        return tuple(values)
    def field(self,key):
        widget=self.ed[key]
        return (widget.currentText() if isinstance(widget,QComboBox) else widget.text()).strip()
    def status(self):return self.status_box.currentText()
    def species(self):return self.species_edit.text().strip()
    def accept(self):
        # название обязательно (в БД поле NOT NULL)
        if not self.ed["name"].text().strip():
            QMessageBox.warning(self,"Проверка","Укажите название растения");self.ed["name"].setFocus();return
        super().accept()

class FileOperation(QThread):
    """Выполняет файловую операцию вне потока интерфейса."""
    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.operation()
        except Exception as exc:
            self.error = str(exc)


class Main(QMainWindow):
    def __init__(self):
        super().__init__();self._database_closed=False;self._file_worker=None
        for directory in (DBDIR, PHOTOS, BACKUPS):directory.mkdir(parents=True,exist_ok=True)
        self.db=DBStore();migrate(self.db.c,DB);self.setWindowTitle("Garden Nursery Manager 3.0");self.resize(1360,850);self.setMinimumSize(1050,700)
        # Виджеты страниц создаются фабричными методами ниже, но атрибуты
        # объявлены здесь заранее для явной структуры состояния окна.
        self.metrics=[]
        self.pop=None
        self.latest=None
        self.search=None
        self.cat=None
        self.st=None
        self.report=None
        self.hist=None
        self.order_report=None
        self.orders_report=None
        self.sources_table=None
        central=QWidget();h=QHBoxLayout(central);h.setContentsMargins(0,0,0,0);h.setSpacing(0)
        side=QFrame();side.setObjectName("side");side.setFixedWidth(215);sl=QVBoxLayout(side);sl.setContentsMargins(12,18,12,12)
        brand=QLabel("Garden Nursery\nManager 3.0");brand.setObjectName("brand");sl.addWidget(brand);sl.addSpacing(18)
        self.stack=QStackedWidget();self.pages={};self.navButtons=[];self.ops={}
        titles=["Главная","Каталог растений","Поступления","Продажи","Склад","Списания","Покупатели","Заказы","Контент","Отчёты","Резервные копии","Настройки"]
        for t in titles:
            b=QPushButton("   "+t);b.setObjectName("nav");b.setCheckable(True);b.clicked.connect(lambda _,name=t:self.navigate(name));sl.addWidget(b);self.navButtons.append(b)
        sl.addStretch();sl.addWidget(QLabel("Ваш помощник в питомнике",alignment=Qt.AlignmentFlag.AlignCenter))
        h.addWidget(side);h.addWidget(self.stack,1);self.setCentralWidget(central)
        self.pages["Главная"]=self.dashboard()
        self.pages["Каталог растений"]=self.catalog()
        for title,kind in [("Поступления","PURCHASE"),("Продажи","SALE"),("Списания","WRITE_OFF")]:self.pages[title]=self.operation(kind,title)
        self.pages["Склад"]=self.stock();self.pages["Покупатели"]=CustomersPage(self.db.c);self.pages["Заказы"]=OrdersPage(self.db.c);self.pages["Контент"]=ContentPage(self.db.c,PHOTOS,secrets=SECRET_STORE);self.pages["Покупатели"].orders_requested.connect(self.open_customer_orders);self.pages["Отчёты"]=self.reports();self.pages["Резервные копии"]=self.backups();self.pages["Настройки"]=SettingsPage(self.db.c)
        self.pages["Заказы"].orders_changed.connect(lambda: self.refresh(refresh_orders=False, refresh_content=False))
        for p in self.pages.values():self.stack.addWidget(p)
        self.navigate("Главная");self.refresh()
    @staticmethod
    def page():
        w=QWidget();w.setObjectName("page");l=QVBoxLayout(w);l.setContentsMargins(20,18,20,18);l.setSpacing(12);return w,l
    @staticmethod
    def header(l,title,sub=""):
        x=QLabel(title);x.setObjectName("title");l.addWidget(x)
        if sub:y=QLabel(sub);y.setStyleSheet("color:#68776a");l.addWidget(y)
    @staticmethod
    def card():
        f=QFrame();f.setObjectName("card");v=QVBoxLayout(f);v.setContentsMargins(14,12,14,12);return f,v
    def open_customer_orders(self, customer_id):
        self.pages["Заказы"].show_customer_orders(customer_id)
        self.navigate("Заказы")
    def navigate(self,t):
        self.stack.setCurrentWidget(self.pages[t])
        for b in self.navButtons:
            b.setChecked(b.text().strip() == t)
    def dashboard(self):
        w,l=self.page();self.header(l,"Главная","Обзор питомника • локальные данные • RUB")
        grid=QGridLayout();l.addLayout(grid);self.metrics=[]
        for i,(label,icon) in enumerate([("Всего позиций","🌱"),("Продано сегодня","🛒"),("Выручка сегодня","💰"),("Прибыль за месяц","📈")]):
            f,v=self.card();v.addWidget(QLabel(icon+"  "+label));num=QLabel("—");num.setObjectName("metric");v.addWidget(num);v.addWidget(QLabel("Автоматическое обновление"));grid.addWidget(f,0,i);self.metrics.append(num)
        split=QHBoxLayout();l.addLayout(split,1)
        f,v=self.card();v.addWidget(QLabel("Каталог (топ)"));self.pop=QTableWidget(0,4);self.pop.setHorizontalHeaderLabels(["Название","Форма","Остаток","Цена"]);self.pop.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.pop.horizontalHeader().setStretchLastSection(False);self.pop.verticalHeader().setDefaultSectionSize(30);v.addWidget(self.pop);split.addWidget(f,3)
        f,v=self.card();v.addWidget(QLabel("Последние операции"));self.latest=QTableWidget(0,4);self.latest.setHorizontalHeaderLabels(["Дата","Операция","Растение","Сумма"]);self.latest.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.latest.horizontalHeader().setStretchLastSection(False);self.latest.verticalHeader().setDefaultSectionSize(30);v.addWidget(self.latest);split.addWidget(f,2)
        return w
    def catalog(self):
        w,l=self.page();self.header(l,"Каталог растений","Фото, сорт, размеры, остатки и цены")
        row=QHBoxLayout();self.search=QLineEdit();self.search.setPlaceholderText("Поиск…");self.search.textChanged.connect(self.refresh_catalog);row.addWidget(self.search,1);imp=QPushButton("Импорт списка");imp.setObjectName("secondary");imp.clicked.connect(self.import_catalog);row.addWidget(imp);imp2=QPushButton("Импорт позиций (Excel)");imp2.setObjectName("secondary");imp2.clicked.connect(self.import_positions_xlsx);row.addWidget(imp2);b=QPushButton("＋ Новое растение");b.clicked.connect(self.add);row.addWidget(b);l.addLayout(row)
        self.cat=QTableWidget(0,8);self.cat.setHorizontalHeaderLabels(["Артикул","Название","Категория","Форма","Статус","Остаток","Закупка","Розница"]);self.cat.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.cat.horizontalHeader().setStretchLastSection(False);self.cat.setColumnWidth(1,300);self.cat.horizontalHeader().setMinimumSectionSize(70);self.cat.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);self.cat.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);self.cat.doubleClicked.connect(self.edit);self.cat.verticalHeader().setDefaultSectionSize(30);l.addWidget(self.cat,1)
        row=QHBoxLayout();b=QPushButton("Редактировать");b.clicked.connect(self.edit);d=QPushButton("Архивировать");d.setObjectName("secondary");d.clicked.connect(self.delete);row.addWidget(b);row.addWidget(d)
        materials = QPushButton("Материалы растения")
        materials.clicked.connect(self.open_materials)
        row.addWidget(materials)
        row.addStretch();l.addLayout(row);return w

    def open_materials(self):
        plant = self.db.get(self.selected())
        open_card(self, self.db.c, plant["species_id"] if plant else None,
                  self.pages["Контент"], plant["id"] if plant else None)
        self.refresh_catalog()

    def operation(self, kind: str, title):
        w,l=self.page();self.header(l,title,{"PURCHASE":"Приёмка растений на склад","SALE":"Быстрая продажа: создаёт заказ и проводит его до завершения","WRITE_OFF":"Списание растений"}[kind])
        f,v=self.card();form=QFormLayout();v.addLayout(form);combo=QComboBox();combo.setEditable(True);combo.setMinimumWidth(320)
        model=QStandardItemModel(combo);combo.setModel(model)  # модель со stable-id в UserRole: поиск по названию не сбивает выбор
        qty=QSpinBox();qty.setRange(1,1000000);note=QLineEdit()
        cost=QDoubleSpinBox() if kind=="PURCHASE" else None
        price=QDoubleSpinBox() if kind=="SALE" else None
        for money_input in (cost,price):
            if money_input is not None:money_input.setMaximum(1e9);money_input.setDecimals(2)
        if price is not None:
            price.setSpecialValueText("Из карточки")
        self.ops[kind]={"combo":combo,"qty":qty,"cost":cost,"price":price,"note":note}
        form.addRow("Растение",combo);form.addRow("Количество",qty)
        if kind=="SALE":source=QComboBox();source.addItems(SOURCES);self.ops[kind]["source"]=source;form.addRow("Источник",source)
        if cost is not None:
            form.addRow("Закупка за шт., ₽",cost)
        if price is not None:
            form.addRow("Продажа за шт., ₽",price)
        form.addRow("Комментарий",note);btn=QPushButton("Провести операцию");form.addRow(btn);l.addWidget(f);l.addStretch()
        btn.clicked.connect(lambda:self.do_move_page(kind));return w
    def stock(self):
        w,l=self.page();self.header(l,"Склад","Остатки и стоимость")
        self.st=QTableWidget(0,6);self.st.setHorizontalHeaderLabels(["Растение","Категория","Форма поставки","Шт.","Закупка","Стоимость остатков"]);self.st.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.st.horizontalHeader().setStretchLastSection(False);self.st.setColumnWidth(0,300);self.st.horizontalHeader().setMinimumSectionSize(70);self.st.verticalHeader().setDefaultSectionSize(30);l.addWidget(self.st,1);return w
    def reports(self):
        w,l=self.page();self.header(l,"Отчёты","История операций и показатели")
        self.report=QLabel();self.report.setObjectName("title");self.report.setWordWrap(True);l.addWidget(self.report);b=QPushButton("Экспорт CSV");b.clicked.connect(self.export);l.addWidget(b,alignment=Qt.AlignmentFlag.AlignLeft)
        self.hist=QTableWidget(0,7);self.hist.setHorizontalHeaderLabels(["Дата","Растение","Тип","Количество","Закупка","Продажа","Комментарий"]);self.hist.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.hist.horizontalHeader().setStretchLastSection(False);self.hist.setColumnWidth(1,300);self.hist.horizontalHeader().setMinimumSectionSize(70);self.hist.verticalHeader().setDefaultSectionSize(30);l.addWidget(self.hist,1)
        self.order_report=QLabel();self.order_report.setWordWrap(True);l.addWidget(self.order_report)
        self.orders_report=QTableWidget(0,5);self.orders_report.setHorizontalHeaderLabels(["Заказ","Дата","Покупатель","Статус","Итого"]);self.orders_report.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.orders_report.horizontalHeader().setStretchLastSection(False);self.orders_report.setMaximumHeight(190);l.addWidget(self.orders_report)
        l.addWidget(QLabel("Заказы и выручка по источникам (отгруженные, доставленные, завершённые)"))
        self.sources_table=QTableWidget(0,5)
        self.sources_table.setHorizontalHeaderLabels(["Источник","Заказов в этом году","Сумма в этом году","Заказов всего","Сумма всего"])
        self.sources_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.sources_table.horizontalHeader().setStretchLastSection(False)
        for column, width in enumerate((260, 170, 170, 130, 150)):
            self.sources_table.setColumnWidth(column, width)
        self.sources_table.horizontalHeader().setMinimumSectionSize(110)
        self.sources_table.setMaximumHeight(230)
        l.addWidget(self.sources_table)
        return w
    def backups(self):
        w,l=self.page();self.header(l,"Резервные копии","Автоматически при закрытии • хранится 30 копий")
        f,v=self.card();v.addWidget(QLabel("База: "+str(DB)));v.addWidget(QLabel("Резервные копии: "+str(BACKUPS)));b=QPushButton("Создать копию сейчас");b.clicked.connect(self.make_backup);v.addWidget(b);restore=QPushButton("Восстановить из копии");restore.setObjectName("secondary");restore.clicked.connect(self.restore_backup);v.addWidget(restore);l.addWidget(f);l.addStretch();return w
    def _file_available(self):
        if self._file_worker is not None or self.pages["Контент"].delivery_in_progress:
            QMessageBox.warning(self, "Файловая операция", "Дождитесь окончания текущей операции.")
            return False
        return True

    def _start_file_operation(self, title, operation, on_success, on_error=None):
        self._file_worker = FileOperation(operation, self)
        self._file_callbacks = (title, on_success, on_error)
        central_widget = self.centralWidget()
        if central_widget is not None:
            central_widget.setEnabled(False)
        self.statusBar().showMessage(title + "…")
        self._file_worker.finished.connect(self._finish_file_operation)
        self._file_worker.start()

    def _finish_file_operation(self):
        worker = self._file_worker
        worker.wait()
        title, on_success, on_error = self._file_callbacks
        self._file_worker = None
        self._file_callbacks = None
        central_widget = self.centralWidget()
        if central_widget is not None:
            central_widget.setEnabled(True)
        self.statusBar().clearMessage()
        if worker.error is not None:
            QMessageBox.warning(self, title, worker.error)
            if on_error is not None:
                on_error()
        else:
            on_success(worker.result)
        worker.deleteLater()

    def make_backup(self):
        if not self._file_available():return
        self._start_file_operation("Резервное копирование", lambda: create_backup(DB, BACKUPS, PHOTOS),
                                   lambda f: QMessageBox.information(self,"Резервные копии","Копия сохранена:\n"+str(f)))

    def restore_backup(self):
        if not self._file_available():return
        path,_=QFileDialog.getOpenFileName(
            self,"Выберите резервную копию",str(BACKUPS),"SQLite (*.sqlite3)"
        )
        if not path:
            return
        answer=QMessageBox.question(
            self,"Восстановление базы",
            "Текущая база и фотографии будут заменены выбранной копией. "
            "Перед заменой будет создана дополнительная резервная копия. "
            "Приложение закроется; после восстановления его нужно запустить снова. Продолжить?"
        )
        if answer!=QMessageBox.StandardButton.Yes or not self.pages["Контент"].autosave():
            return
        # SQLite используется только из своего потока. Закрываем текущее соединение
        # до замены файла; резервирование и WAL checkpoint выполнит сервис.
        self.db.c.close()
        self._database_closed=True

        def restored(pre_restore):
            QMessageBox.information(self,"Восстановление завершено",
                "Данные восстановлены. Предыдущая база сохранена в копии:\n"
                +str(pre_restore)+"\n\nЗапустите приложение повторно.")
            QApplication.quit()

        self._start_file_operation("Восстановление базы", lambda: restore_database(path,DB,BACKUPS,PHOTOS),
                                   restored, QApplication.quit)
    @staticmethod
    def rows(table,data,fn):
        table.setRowCount(len(data))
        for r,x in enumerate(data):
            vals=fn(x)
            for c,val in enumerate(vals):
                it=QTableWidgetItem(str(val) if val is not None else "")
                if isinstance(val,(int,float))and c>0:it.setTextAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
                table.setItem(r,c,it)
            if table.item(r,0):table.item(r,0).setData(Qt.ItemDataRole.UserRole,x["id"])
    def refresh_catalog(self):
        if not hasattr(self, "cat"):
            return
        plants = self.db.plants(self.search.text())
        self.rows(self.cat,plants,lambda p:[p["sku"],p["name"],p["category"],p["pot"],p["status"],p["qty"],rub(from_kopecks(p["cost_kop"])),rub(from_kopecks(p["price_kop"]))])
        catalog_covers(self.db.c, self.cat, plants)
    def selected(self):
        r=self.cat.currentRow()
        return self.cat.item(r,0).data(Qt.ItemDataRole.UserRole) if r>=0 and self.cat.item(r,0) else None
    @staticmethod
    def _import_with_backup(importer, path):
        if not backup():
            raise ValueError("Импорт отменён: не удалось создать проверенную резервную копию")
        database = Database(DB)
        try:
            return importer(database.connection, path)
        finally:
            database.close()

    def import_catalog(self):
        if not self._file_available():return
        path,_=QFileDialog.getOpenFileName(self,"Импорт растений","","CSV/TXT (*.csv *.txt)")
        if path:
            self._start_file_operation("Импорт растений", lambda: self._import_with_backup(import_plants, path),
                                       self._catalog_imported)

    def _catalog_imported(self, result):
        self.refresh()
        message=f"Добавлено: {result['added']}\nПропущено (уже есть): {result['skipped']}"
        if result["errors"]:
            message+="\n\nСтроки с ошибками:\n"+"\n".join(result["errors"][:20])
            if len(result["errors"])>20:message+=f"\n… и ещё {len(result['errors'])-20}"
        QMessageBox.information(self,"Импорт растений",message)

    def import_positions_xlsx(self):
        if not self._file_available():return
        path,_=QFileDialog.getOpenFileName(self,"Импорт позиций","","Excel (*.xlsx)")
        if path:
            self._start_file_operation("Импорт позиций", lambda: self._import_with_backup(import_positions, path),
                                       self._positions_imported)

    def _positions_imported(self, result):
        self.refresh()
        message=f"Добавлено позиций: {result['added']}\nУже были в каталоге: {result['skipped']}\nБез цены (внесите вручную): {result['no_price']}"
        if result["errors"]:
            message+="\n\nСтроки с ошибками:\n"+"\n".join(result["errors"][:20])
            if len(result["errors"])>20:message+=f"\n… и ещё {len(result['errors'])-20}"
        if result["conflicts"]:
            message+=f"\n\nСовпадения с расхождениями ({len(result['conflicts'])}):\n"+"\n".join(result["conflicts"][:20])
            if len(result["conflicts"])>20:message+=f"\n… и ещё {len(result['conflicts'])-20}"
        QMessageBox.information(self,"Импорт позиций",message)
    def add(self):
        d=PlantForm(self)
        if d.exec():
            self._save_position_form(d)
    def edit(self):
        i=self.selected()
        if i:
            plant=self.db.get(i);d=PlantForm(self,plant,self.db.species_of(plant))
            if d.exec():
                self._save_position_form(d,i)
    def _save_position_form(self,form,position_id=None):
        try:
            self.db.save(form.data(),position_id,status=form.status(),species=form.species())
            form.copied_photo = None
            self.refresh()
        except Exception as exc:
            message = str(exc)
            if form.copied_photo is not None:
                try:
                    form.copied_photo.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    message += f"\nНе удалось убрать фото после ошибки: {cleanup_error}"
            QMessageBox.warning(self,"Ошибка",message)
    def delete(self):
        i=self.selected()
        if i and QMessageBox.question(self,"Архивировать","Убрать карточку из активного каталога? История операций и документы заказов сохранятся. Продолжить?")==QMessageBox.StandardButton.Yes:
            try:
                self.db.archive(i)
                self.refresh()
            except ValueError as exc:
                QMessageBox.warning(self,"Архивация невозможна",str(exc))
    def do_move_page(self, k: str):
        o=self.ops[k];self.do_move(k,o["combo"],o["qty"],o.get("cost"),o.get("price"),o["note"])
    def do_move(self, k: str, combo, qty, cost, price, note):
        try:
            pid=combo.currentData()
            if pid is None:
                # пользователь ввёл текст вручную — попробуем найти точное название
                text=combo.currentText().strip()
                found=[p for p in self.db.plants() if p["name"]==text]
                if len(found)==1:pid=found[0]["id"]
            if pid is None:raise ValueError("Выберите растение из списка")
            p=self.db.get(pid)
            c=cost.value() if (k=="PURCHASE" and cost is not None) else from_kopecks(p["cost_kop"])
            if k=="SALE":
                sale_price = money_to_kopecks(price.value()) if price is not None and price.value()>0 else p["price_kop"]
                quick_sale(self.db.c,pid,qty.value(),sale_price,source=self.ops["SALE"]["source"].currentText(),note=note.text())
            else:self.db.move(pid,k,qty.value(),c,from_kopecks(p["price_kop"]),note.text())
            QMessageBox.information(self,"Готово","Операция сохранена");qty.setValue(1);note.clear();self.refresh()
        except Exception as e:QMessageBox.warning(self,"Ошибка",str(e))
    def refresh(self, *, refresh_orders=True, refresh_content=True):
        self.refresh_catalog();plants=self.db.plants()
        for kind in ("PURCHASE","SALE","WRITE_OFF"):
            combo=self.ops[kind]["combo"];model=combo.model();sel=combo.currentData();txt=combo.currentText();model.clear()
            for p in plants:
                form = p["pot"] or "форма не указана"
                available = (p["qty"] or 0) - (p["qty_reserved"] or 0)
                stock_label = f'остаток {p["qty"]}' if kind=="PURCHASE" else f'доступно {available}'
                it=QStandardItem(f'{p["name"]} • {form} • {stock_label} шт.');it.setData(p["id"],Qt.ItemDataRole.UserRole);model.appendRow(it)
            for i in range(model.rowCount()):
                if model.item(i).data(Qt.ItemDataRole.UserRole)==sel:combo.setCurrentIndex(i);break
            else:
                combo.setCurrentIndex(-1);combo.setEditText(txt)
        s=self.db.summary()
        for widget,val in zip(self.metrics,[s["count"] or 0,s["sold_today"] or 0,rub(s["revenue_today"]),rub(s["profit_month"])]):widget.setText(str(val))
        top=sorted(plants,key=lambda plant_row:(plant_row["qty"] or 0)*(plant_row["price_kop"] or 0),reverse=True)
        self.rows(self.pop,top[:8],lambda plant_row:[plant_row["name"],plant_row["pot"],plant_row["qty"],rub(from_kopecks(plant_row["price_kop"]))])
        self.rows(self.st,plants,lambda plant_row:[plant_row["name"],plant_row["category"],plant_row["pot"],plant_row["qty"],rub(from_kopecks(plant_row["cost_kop"])),rub(from_kopecks((plant_row["qty"] or 0)*(plant_row["cost_kop"] or 0)))])
        self.fill_rows(self.sources_table,sources_report(self.db.c,datetime.now().year))
        if refresh_orders:self.pages["Заказы"].refresh()
        if refresh_content:self.pages["Контент"].refresh()
        hist=self.db.history()
        self.rows(self.latest,hist[:8],lambda move_row:[(move_row["created"] or "")[-8:],KINDS.get(move_row["kind"],move_row["kind"]),move_row["name"] or "—",rub(from_kopecks((move_row["qty"] or 0)*(move_row["price_kop"] if move_row["kind"]=="SALE" else move_row["cost_kop"])))])
        self.rows(self.hist,hist,lambda move_row:[move_row["created"],move_row["name"] or "—",KINDS.get(move_row["kind"],move_row["kind"]),move_row["qty"],rub(from_kopecks(move_row["cost_kop"])),rub(from_kopecks(move_row["price_kop"])),move_row["note"]])
        self.report.setText(f'Остаток: {s["qty"] or 0} шт. • Стоимость закупки: {rub(s["cost"])} • Розничная оценка: {rub(s["value"])}\nВыручка сегодня: {rub(s["revenue_today"])} • Прибыль сегодня: {rub(s["profit_today"])}\nВыручка за месяц: {rub(s["revenue_month"])} • Прибыль за месяц: {rub(s["profit_month"])}')
        order_stats=self.db.c.execute("SELECT COUNT(*) count,COALESCE(SUM(total_kop),0) total,COALESCE(SUM(line_discount_total_kop+order_discount_kop),0) discounts FROM orders WHERE status IN ('shipped','delivered','completed')").fetchone()
        self.order_report.setText(f'Отгруженные заказы: {order_stats["count"]} • Сумма заказов: {rub(from_kopecks(order_stats["total"]))} • Скидки: {rub(from_kopecks(order_stats["discounts"]))}')
        order_rows=self.db.c.execute("SELECT o.id,o.number,o.created_at,o.status,o.total_kop,COALESCE(json_extract(o.customer_snapshot_json,'$.full_name'),c.full_name,NULLIF(o.contact,''),'—') customer FROM orders o LEFT JOIN customers c ON c.id=o.customer_id ORDER BY o.id DESC LIMIT 10").fetchall()
        self.rows(self.orders_report,order_rows,lambda order_row:[order_row["number"],order_row["created_at"],order_row["customer"],{"draft":"Черновик","confirmed":"Подтверждён","assembled":"Собран","shipped":"Отгружен","delivered":"Доставлен","completed":"Завершён","cancelled":"Отменён"}.get(order_row["status"],order_row["status"]),rub(from_kopecks(order_row["total_kop"]))])
    @staticmethod
    def fill_rows(table,data):
        table.setRowCount(len(data))
        for r,row in enumerate(data):
            for c,val in enumerate(row):
                it=QTableWidgetItem(rub(val) if c in (2,4) else str(val))
                if c>0:it.setTextAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
                table.setItem(r,c,it)
    def export(self):
        p,_=QFileDialog.getSaveFileName(self,"CSV","nursery.csv","CSV (*.csv)")
        if p:
            try:
                with open(p,"w",newline="",encoding="utf-8-sig") as f:
                    w=csv.writer(f,delimiter=";");w.writerow(["Дата","Растение","Тип","Количество","Закупка","Продажа","Комментарий"])
                    for move_row in self.db.history():w.writerow([csv_safe_cell(move_row["created"]),csv_safe_cell(move_row["name"] or ""),csv_safe_cell(KINDS.get(move_row["kind"],move_row["kind"])),move_row["qty"],move_row["cost"],move_row["price"],csv_safe_cell(move_row["note"] or "")])
                QMessageBox.information(self,"Экспорт","Файл сохранён: "+p)
            except Exception as e:QMessageBox.warning(self,"Ошибка",str(e))
    def closeEvent(self,e):
        if self._file_worker is not None:
            QMessageBox.warning(self,"Закрытие","Дождитесь окончания файловой операции.")
            e.ignore()
            return
        if self.pages["Контент"].delivery_in_progress:
            QMessageBox.warning(self,"Закрытие","Дождитесь окончания отправки публикации.")
            e.ignore()
            return
        if not self._database_closed:
            e.ignore()
            if not self.pages["Контент"].autosave():
                return
            self._start_file_operation("Резервная копия при закрытии", lambda: create_backup(DB, BACKUPS, PHOTOS),
                                       lambda _: self._close_database(), self._close_database)
            return
        e.accept()

    def _close_database(self):
        self.db.c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.db.c.close()
        self._database_closed=True
        self.close()

if __name__=="__main__":
    application=QApplication(sys.argv);application.setStyle("Fusion");application.setStyleSheet(STYLE);main_window=Main();main_window.show();sys.exit(application.exec())
