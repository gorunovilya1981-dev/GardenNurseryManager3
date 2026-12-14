"""DDL новой схемы приложения."""
SCHEMA_VERSION = 4
NEW_TABLES = (
"""CREATE TABLE IF NOT EXISTS customers (
 id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, phone TEXT NOT NULL, phone_norm TEXT,
 email TEXT, client_type TEXT NOT NULL DEFAULT 'individual' CHECK(client_type IN ('individual','company')),
 inn TEXT, comment TEXT, personal_discount_pct REAL NOT NULL DEFAULT 0 CHECK(personal_discount_pct BETWEEN 0 AND 100),
 is_archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
"""CREATE TABLE IF NOT EXISTS customer_addresses (
 id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), address TEXT NOT NULL,
 is_primary INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
"""CREATE TABLE IF NOT EXISTS orders (
 id INTEGER PRIMARY KEY, number TEXT NOT NULL UNIQUE, status TEXT NOT NULL, payment_status TEXT NOT NULL,
 payment_method TEXT, customer_id INTEGER REFERENCES customers(id), customer_snapshot_json TEXT,
 address_text TEXT, delivery_date TEXT, delivery_cost_kop INTEGER NOT NULL DEFAULT 0 CHECK(delivery_cost_kop>=0),
 manager TEXT, comment TEXT, internal_note TEXT, subtotal_gross_kop INTEGER NOT NULL DEFAULT 0,
 line_discount_total_kop INTEGER NOT NULL DEFAULT 0, order_discount_type TEXT, order_discount_value REAL NOT NULL DEFAULT 0,
 order_discount_kop INTEGER NOT NULL DEFAULT 0, total_kop INTEGER NOT NULL DEFAULT 0 CHECK(total_kop>=0),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 confirmed_at TEXT, assembled_at TEXT, shipped_at TEXT, delivered_at TEXT, completed_at TEXT,
 cancelled_at TEXT, cancel_reason TEXT)""",
"""CREATE TABLE IF NOT EXISTS order_items (
 id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
 plant_id INTEGER REFERENCES plants(id) ON DELETE SET NULL, sku_snapshot TEXT, name_snapshot TEXT NOT NULL,
 latin_snapshot TEXT, variety_snapshot TEXT, pot_snapshot TEXT, qty REAL NOT NULL CHECK(qty>0),
 unit_price_kop INTEGER NOT NULL CHECK(unit_price_kop>=0), unit_cost_kop INTEGER NOT NULL DEFAULT 0 CHECK(unit_cost_kop>=0),
 line_discount_type TEXT, line_discount_value REAL NOT NULL DEFAULT 0, line_discount_kop INTEGER NOT NULL DEFAULT 0,
 allocated_order_discount_kop INTEGER NOT NULL DEFAULT 0, line_gross_kop INTEGER NOT NULL DEFAULT 0,
 line_net_kop INTEGER NOT NULL DEFAULT 0, is_free_line INTEGER NOT NULL DEFAULT 0, note TEXT,
 sort_order INTEGER NOT NULL DEFAULT 0)""",
"""CREATE TABLE IF NOT EXISTS order_changes (
 id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, actor TEXT, action TEXT NOT NULL, details_json TEXT)""",
"""CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)""",
)
INDEXES = (
"CREATE INDEX IF NOT EXISTS idx_plants_name ON plants(name)",
"CREATE INDEX IF NOT EXISTS idx_plants_sku ON plants(sku)",
"CREATE INDEX IF NOT EXISTS idx_plants_category ON plants(category)",
"CREATE INDEX IF NOT EXISTS idx_moves_plant_id ON moves(plant_id)",
"CREATE INDEX IF NOT EXISTS idx_moves_kind ON moves(kind)",
"CREATE INDEX IF NOT EXISTS idx_moves_created ON moves(created)",
"CREATE INDEX IF NOT EXISTS idx_moves_order_id ON moves(order_id)",
"CREATE INDEX IF NOT EXISTS idx_customers_full_name ON customers(full_name)",
"CREATE INDEX IF NOT EXISTS idx_customers_phone_norm ON customers(phone_norm)",
"CREATE INDEX IF NOT EXISTS idx_customer_addresses_customer ON customer_addresses(customer_id)",
"CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id)",
"CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)",
"CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at)",
"CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items(order_id)",
"CREATE INDEX IF NOT EXISTS idx_order_items_plant ON order_items(plant_id)",
"CREATE INDEX IF NOT EXISTS idx_plants_archived ON plants(is_archived)",
"CREATE INDEX IF NOT EXISTS idx_moves_created_utc ON moves(created_at_utc)",
)
