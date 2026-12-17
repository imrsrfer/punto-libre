"""SQLite storage, schema, transactions, and online backups."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 5

DEFAULT_SETTINGS: dict[str, str] = {
    "store_name": "Mi tienda",
    "store_address": "",
    "store_phone": "",
    "store_tax_id": "",
    "receipt_footer": "¡Gracias por su compra!",
    "currency_symbol": "$",
    "low_stock_default": "5",
    "allow_negative_stock": "0",
    "country_code": "PA",
    "locale": "es-PA",
    "currency_code": "USD",
    "ruc_dv": "",
    "taxpayer_type": "2",
    "legal_name": "",
    "fiscal_email": "",
    "dgi_branch_code": "0000",
    "dgi_billing_point": "001",
    "dgi_environment": "test",
    "dgi_location_code": "",
    "dgi_province": "",
    "dgi_district": "",
    "dgi_corregimiento": "",
    "dgi_pac_provider": "",
    "dgi_pac_endpoint": "",
    "dgi_certificate_ready": "0",
    "tax_classification_reviewed": "0",
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL COLLATE NOCASE UNIQUE,
    name TEXT NOT NULL,
    phone TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    credit_limit_cents INTEGER NOT NULL DEFAULT 0 CHECK (credit_limit_cents >= 0),
    balance_cents INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL COLLATE NOCASE UNIQUE,
    name TEXT NOT NULL,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    stock INTEGER NOT NULL DEFAULT 0,
    min_stock INTEGER NOT NULL DEFAULT 0 CHECK (min_stock >= 0),
    tax_code TEXT NOT NULL DEFAULT '01' CHECK (tax_code IN ('00', '01', '02', '03')),
    tax_assumed INTEGER NOT NULL DEFAULT 0 CHECK (tax_assumed IN (0, 1)),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folio TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    subtotal_cents INTEGER NOT NULL CHECK (subtotal_cents >= 0),
    discount_cents INTEGER NOT NULL DEFAULT 0 CHECK (discount_cents >= 0),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    paid_cents INTEGER NOT NULL CHECK (paid_cents >= 0),
    change_cents INTEGER NOT NULL DEFAULT 0 CHECK (change_cents >= 0),
    payment_method TEXT NOT NULL CHECK (payment_method IN ('cash', 'card', 'transfer')),
    payment_rail TEXT NOT NULL DEFAULT '',
    payment_reference TEXT NOT NULL DEFAULT '',
    customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed', 'voided')),
    voided_at TEXT,
    void_reason TEXT
);

CREATE TABLE IF NOT EXISTS sale_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE RESTRICT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    sku TEXT NOT NULL,
    name TEXT NOT NULL,
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    tax_code TEXT NOT NULL DEFAULT '01' CHECK (tax_code IN ('00', '01', '02', '03')),
    tax_assumed INTEGER NOT NULL DEFAULT 0 CHECK (tax_assumed IN (0, 1)),
    line_total_cents INTEGER NOT NULL CHECK (line_total_cents >= 0)
);

CREATE TABLE IF NOT EXISTS inventory_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    reference_type TEXT,
    reference_id INTEGER,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sale_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    method TEXT NOT NULL CHECK (method IN ('cash', 'card', 'clave', 'yappy', 'ach', 'transfer', 'credit')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    tendered_cents INTEGER NOT NULL DEFAULT 0 CHECK (tendered_cents >= 0),
    reference TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS credit_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    method TEXT NOT NULL CHECK (method IN ('cash', 'card', 'clave', 'yappy', 'ach', 'transfer')),
    reference TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customer_account_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK (kind IN ('charge', 'payment', 'charge_reversal', 'adjustment')),
    amount_cents INTEGER NOT NULL,
    balance_after_cents INTEGER NOT NULL,
    sale_id INTEGER REFERENCES sales(id) ON DELETE SET NULL,
    credit_payment_id INTEGER REFERENCES credit_payments(id) ON DELETE SET NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cash_shifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    register_name TEXT NOT NULL DEFAULT 'Caja 1',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    opening_cash_cents INTEGER NOT NULL DEFAULT 0 CHECK (opening_cash_cents >= 0),
    opened_at TEXT NOT NULL,
    opening_note TEXT NOT NULL DEFAULT '',
    closed_at TEXT,
    expected_cash_cents INTEGER,
    counted_cash_cents INTEGER CHECK (counted_cash_cents IS NULL OR counted_cash_cents >= 0),
    difference_cents INTEGER,
    closing_note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS cash_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id INTEGER REFERENCES cash_shifts(id) ON DELETE SET NULL,
    kind TEXT NOT NULL CHECK (kind IN ('sale_cash', 'sale_void_cash', 'credit_payment_cash', 'cash_in', 'cash_out')),
    amount_cents INTEGER NOT NULL,
    reference_type TEXT,
    reference_id INTEGER,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_products_category ON products(category_id);
CREATE INDEX IF NOT EXISTS idx_products_active ON products(active);
CREATE INDEX IF NOT EXISTS idx_sales_created_at ON sales(created_at);
CREATE INDEX IF NOT EXISTS idx_sales_status ON sales(status);
CREATE INDEX IF NOT EXISTS idx_sale_items_sale ON sale_items(sale_id);
CREATE INDEX IF NOT EXISTS idx_sale_items_product ON sale_items(product_id);
CREATE INDEX IF NOT EXISTS idx_movements_product ON inventory_movements(product_id, created_at);
CREATE INDEX IF NOT EXISTS idx_customers_name ON customers(name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_sale_payments_sale ON sale_payments(sale_id);
CREATE INDEX IF NOT EXISTS idx_sale_payments_method ON sale_payments(method);
CREATE INDEX IF NOT EXISTS idx_credit_payments_customer ON credit_payments(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_account_customer ON customer_account_movements(customer_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_open_cash_shift ON cash_shifts(status) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS idx_cash_movements_shift ON cash_movements(shift_id, created_at);
"""


def utc_now() -> str:
    """Return a sortable UTC timestamp with an explicit timezone."""

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    """Owns the SQLite file and gives each operation its own connection."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def initialize(self) -> None:
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA_SQL)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"La base usa la versión {version}, más nueva que la soportada ({SCHEMA_VERSION})."
                )
            if version < 2:
                self._add_column_if_missing(
                    conn,
                    "products",
                    "tax_code",
                    "TEXT NOT NULL DEFAULT '01' CHECK (tax_code IN ('00', '01', '02', '03'))",
                )
                self._add_column_if_missing(
                    conn,
                    "sales",
                    "payment_rail",
                    "TEXT NOT NULL DEFAULT ''",
                )
                self._add_column_if_missing(
                    conn,
                    "sales",
                    "payment_reference",
                    "TEXT NOT NULL DEFAULT ''",
                )
                self._add_column_if_missing(
                    conn,
                    "sale_items",
                    "tax_code",
                    "TEXT NOT NULL DEFAULT '01' CHECK (tax_code IN ('00', '01', '02', '03'))",
                )
            if version < 3:
                self._add_column_if_missing(
                    conn,
                    "products",
                    "tax_assumed",
                    "INTEGER NOT NULL DEFAULT 0 CHECK (tax_assumed IN (0, 1))",
                )
                self._add_column_if_missing(
                    conn,
                    "sale_items",
                    "tax_assumed",
                    "INTEGER NOT NULL DEFAULT 0 CHECK (tax_assumed IN (0, 1))",
                )
                if version > 0:
                    # Existing rows predate explicit tax review. Do not let the
                    # migration's default ITBMS code masquerade as reviewed data.
                    conn.execute("UPDATE products SET tax_assumed = 1")
                    conn.execute("UPDATE sale_items SET tax_assumed = 1")
            if version < 4:
                self._add_column_if_missing(
                    conn,
                    "sales",
                    "customer_id",
                    "INTEGER REFERENCES customers(id) ON DELETE SET NULL",
                )
                if version > 0:
                    # Freeze each historical sale's payment breakdown. Legacy
                    # cash sales store tendered cash; non-cash sales store total.
                    conn.execute(
                        """
                        INSERT INTO sale_payments(sale_id, method, amount_cents,
                                                  tendered_cents, reference, created_at)
                        SELECT s.id,
                               CASE WHEN s.payment_rail <> '' THEN s.payment_rail ELSE s.payment_method END,
                               s.total_cents,
                               CASE WHEN s.payment_method = 'cash' THEN s.paid_cents ELSE s.total_cents END,
                               s.payment_reference,
                               s.created_at
                        FROM sales s
                        WHERE NOT EXISTS (SELECT 1 FROM sale_payments sp WHERE sp.sale_id = s.id)
                        """
                    )
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sales_reference "
                "ON sales(payment_rail, payment_reference)"
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_sales_unique_confirmation
                BEFORE INSERT ON sales
                WHEN NEW.payment_reference <> ''
                  AND NEW.payment_rail IN ('yappy', 'clave', 'ach', 'transfer')
                  AND EXISTS (
                      SELECT 1 FROM sales
                      WHERE payment_rail = NEW.payment_rail
                        AND payment_reference = NEW.payment_reference COLLATE NOCASE
                  )
                BEGIN
                    SELECT RAISE(ABORT, 'duplicate_payment_reference');
                END
                """
            )
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value)
                )
        finally:
            conn.close()

    @staticmethod
    def _add_column_if_missing(
        conn: sqlite3.Connection, table: str, column: str, definition: str
    ) -> None:
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def backup(self, output: str | Path | None = None) -> Path:
        """Make a consistent copy with SQLite's online backup API."""

        backups_dir = self.path.parent / "backups"
        backups_dir.mkdir(parents=True, exist_ok=True)
        if output is None:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            destination = backups_dir / f"puntolibre-{stamp}.db"
            counter = 2
            while destination.exists():
                destination = backups_dir / f"puntolibre-{stamp}-{counter}.db"
                counter += 1
        else:
            destination = Path(output).expanduser().resolve()
            destination.parent.mkdir(parents=True, exist_ok=True)
        source = self.connect()
        target = sqlite3.connect(str(destination))
        try:
            source.backup(target)
            target.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            target.close()
            source.close()
        return destination
