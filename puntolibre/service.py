"""Business rules for products, stock, sales, reports, and settings."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .db import DEFAULT_SETTINGS, Database, utc_now
from .errors import (
    ConflictError,
    CreditLimitError,
    InsufficientPaymentError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from .fiscal import (
    TAX_LABELS,
    allocate_discount_cents,
    build_fiscal_draft,
    fiscal_readiness,
    normalize_tax_code,
)
from .migration import parse_products_csv, products_to_csv
from .payments import (
    DUPLICATE_CHECKED_RAILS,
    LEGACY_PAYMENT_CLASS,
    PAYMENT_LABELS,
    PAYMENT_METHODS,
    ManualPaymentGateway,
    PaymentCaptureGateway,
    verify_yappy_ipn_hash,
)

MANUAL_STOCK_REASONS = {"restock", "adjustment", "loss", "return", "other"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _now() -> str:
    return utc_now()


def _text(value: Any, field: str, *, max_length: int, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{field} debe ser texto.")
    value = value.strip()
    if required and not value:
        raise ValidationError(f"{field} es obligatorio.")
    if len(value) > max_length:
        raise ValidationError(f"{field} no puede exceder {max_length} caracteres.")
    return value


def _integer(
    value: Any,
    field: str,
    *,
    minimum: int = 0,
    maximum: int | None = None,
    required: bool = True,
) -> int | None:
    if value is None or value == "":
        if required:
            raise ValidationError(f"{field} es obligatorio.")
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} debe ser un número entero.")
    if value < minimum:
        raise ValidationError(f"{field} no puede ser menor que {minimum}.")
    if maximum is not None and value > maximum:
        raise ValidationError(f"{field} no puede ser mayor que {maximum}.")
    return value


def _date_filter(value: Any, field: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise ValidationError(f"{field} debe usar el formato AAAA-MM-DD.")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError(f"{field} no es una fecha válida.") from exc
    return value


def _like_pattern(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _tax_code_value(value: Any) -> str:
    try:
        return normalize_tax_code(value)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


class POSService:
    """A small service layer shared by the HTTP API and CLI."""

    def __init__(
        self,
        database: Database,
        clock: Callable[[], str] | None = None,
        payment_gateway: PaymentCaptureGateway | None = None,
    ):
        self.db = database
        self.clock = clock or _now
        self.payment_gateway = payment_gateway or ManualPaymentGateway()

    # ------------------------------------------------------------------ settings
    def get_settings(self) -> dict[str, Any]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        raw = dict(DEFAULT_SETTINGS)
        raw.update({row["key"]: row["value"] for row in rows})
        settings: dict[str, Any] = {}
        for key in DEFAULT_SETTINGS:
            if key == "low_stock_default":
                settings[key] = int(raw[key])
            elif key in {
                "allow_negative_stock",
                "dgi_certificate_ready",
                "tax_classification_reviewed",
            }:
                settings[key] = raw[key] == "1"
            else:
                settings[key] = raw[key]
        return settings

    def update_settings(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("La configuración debe ser un objeto.")
        allowed = set(DEFAULT_SETTINGS)
        unknown = set(data) - allowed
        if unknown:
            raise ValidationError("Hay ajustes desconocidos: " + ", ".join(sorted(unknown)))
        limits = {
            "store_name": 80,
            "store_address": 180,
            "store_phone": 40,
            "store_tax_id": 30,
            "receipt_footer": 180,
            "currency_symbol": 4,
            "country_code": 2,
            "locale": 10,
            "currency_code": 3,
            "ruc_dv": 2,
            "legal_name": 200,
            "fiscal_email": 120,
            "dgi_branch_code": 4,
            "dgi_billing_point": 3,
            "dgi_location_code": 8,
            "dgi_province": 50,
            "dgi_district": 50,
            "dgi_corregimiento": 50,
            "dgi_pac_provider": 80,
            "dgi_pac_endpoint": 300,
        }
        updates: dict[str, str] = {}
        for key, max_length in limits.items():
            if key in data:
                required = key in {"store_name", "currency_symbol"}
                updates[key] = _text(
                    data[key], key, max_length=max_length, required=required
                )
        if "low_stock_default" in data:
            low = _integer(data["low_stock_default"], "low_stock_default", maximum=10**7)
            updates["low_stock_default"] = str(low)
        if "allow_negative_stock" in data:
            if not isinstance(data["allow_negative_stock"], bool):
                raise ValidationError("allow_negative_stock debe ser verdadero o falso.")
            updates["allow_negative_stock"] = "1" if data["allow_negative_stock"] else "0"
        if "dgi_certificate_ready" in data:
            if not isinstance(data["dgi_certificate_ready"], bool):
                raise ValidationError("dgi_certificate_ready debe ser verdadero o falso.")
            updates["dgi_certificate_ready"] = "1" if data["dgi_certificate_ready"] else "0"
        if "tax_classification_reviewed" in data:
            if not isinstance(data["tax_classification_reviewed"], bool):
                raise ValidationError("tax_classification_reviewed debe ser verdadero o falso.")
            updates["tax_classification_reviewed"] = (
                "1" if data["tax_classification_reviewed"] else "0"
            )
        if "taxpayer_type" in data:
            if not isinstance(data["taxpayer_type"], str) or data["taxpayer_type"] not in {"1", "2"}:
                raise ValidationError("taxpayer_type debe ser 1 (natural) o 2 (jurídico).")
            updates["taxpayer_type"] = data["taxpayer_type"]
        if "dgi_environment" in data:
            if not isinstance(data["dgi_environment"], str) or data["dgi_environment"] not in {"test", "production"}:
                raise ValidationError("dgi_environment debe ser test o production.")
            updates["dgi_environment"] = data["dgi_environment"]
        if updates:
            with self.db.transaction() as conn:
                for key, value in updates.items():
                    conn.execute(
                        "INSERT INTO settings(key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, value),
                    )
        return self.get_settings()

    # ---------------------------------------------------------------- categories
    def list_categories(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT c.id, c.name, COUNT(p.id) AS product_count "
                "FROM categories c LEFT JOIN products p "
                "ON p.category_id = c.id AND p.active = 1 "
                "GROUP BY c.id ORDER BY c.name COLLATE NOCASE"
            ).fetchall()
        return [dict(row) for row in rows]

    def create_category(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("La categoría debe ser un objeto.")
        name = _text(data.get("name"), "name", max_length=60)
        try:
            with self.db.transaction() as conn:
                cursor = conn.execute("INSERT INTO categories(name) VALUES (?)", (name,))
                category_id = cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            raise ConflictError("Ya existe una categoría con ese nombre.") from exc
        return {"id": category_id, "name": name, "product_count": 0}

    # ---------------------------------------------------------------- customers
    @staticmethod
    def _customer_dict(row: sqlite3.Row) -> dict[str, Any]:
        customer = dict(row)
        customer["active"] = bool(customer["active"])
        customer["available_credit_cents"] = max(
            customer["credit_limit_cents"] - max(customer["balance_cents"], 0), 0
        )
        return customer

    @staticmethod
    def _customer_payload(data: Any, *, creating: bool) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("El cliente debe ser un objeto.")
        allowed = {
            "code",
            "name",
            "phone",
            "address",
            "credit_limit_cents",
            "notes",
            "active",
        }
        unknown = set(data) - allowed
        if unknown:
            raise ValidationError("Hay campos de cliente desconocidos: " + ", ".join(sorted(unknown)))
        values: dict[str, Any] = {}
        if creating or "code" in data:
            values["code"] = _text(
                data.get("code", ""), "code", max_length=30, required=not creating
            ).strip()
        if creating or "name" in data:
            values["name"] = _text(data.get("name"), "name", max_length=120)
        if creating or "phone" in data:
            values["phone"] = _text(
                data.get("phone", ""), "phone", max_length=40, required=False
            )
        if creating or "address" in data:
            values["address"] = _text(
                data.get("address", ""), "address", max_length=160, required=False
            )
        if creating or "notes" in data:
            values["notes"] = _text(
                data.get("notes", ""), "notes", max_length=240, required=False
            )
        if creating or "credit_limit_cents" in data:
            values["credit_limit_cents"] = _integer(
                data.get("credit_limit_cents", 0),
                "credit_limit_cents",
                maximum=10**13,
            )
        if creating or "active" in data:
            raw_active = data.get("active", True)
            if isinstance(raw_active, bool):
                values["active"] = raw_active
            elif raw_active in (0, 1):
                values["active"] = bool(raw_active)
            else:
                raise ValidationError("active debe ser verdadero o falso.")
        if not creating and not values:
            raise ValidationError("No hay cambios para guardar en el cliente.")
        return values

    @staticmethod
    def _next_customer_code(conn: sqlite3.Connection) -> str:
        number = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM customers").fetchone()[0]
        while True:
            code = f"C-{number:04d}"
            if conn.execute("SELECT 1 FROM customers WHERE code = ?", (code,)).fetchone() is None:
                return code
            number += 1

    def list_customers(
        self, query: str = "", *, include_inactive: bool = False
    ) -> list[dict[str, Any]]:
        if not isinstance(query, str) or len(query) > 100:
            raise ValidationError("La búsqueda de clientes debe ser texto de hasta 100 caracteres.")
        sql = "SELECT * FROM customers WHERE 1 = 1 "
        params: list[Any] = []
        if query.strip():
            pattern = _like_pattern(query.strip())
            sql += (
                "AND (code LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' "
                "OR phone LIKE ? ESCAPE '\\') "
            )
            params.extend([pattern, pattern, pattern])
        if not include_inactive:
            sql += "AND active = 1 "
        sql += "ORDER BY active DESC, name COLLATE NOCASE, id"
        with self.db.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._customer_dict(row) for row in rows]

    def get_customer(self, customer_id: int) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        if row is None:
            raise NotFoundError("El cliente no existe.")
        return self._customer_dict(row)

    def create_customer(self, data: dict[str, Any]) -> dict[str, Any]:
        values = self._customer_payload(data, creating=True)
        now = self.clock()
        with self.db.transaction() as conn:
            code = values["code"] or self._next_customer_code(conn)
            if conn.execute("SELECT 1 FROM customers WHERE code = ?", (code,)).fetchone():
                raise ConflictError(f"Ya existe un cliente con el código {code}.")
            cursor = conn.execute(
                "INSERT INTO customers(code, name, phone, address, credit_limit_cents, "
                "balance_cents, notes, active, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
                (
                    code,
                    values["name"],
                    values["phone"],
                    values["address"],
                    values["credit_limit_cents"],
                    values["notes"],
                    int(values["active"]),
                    now,
                    now,
                ),
            )
            customer_id = cursor.lastrowid
        return self.get_customer(customer_id)

    def update_customer(self, customer_id: int, data: dict[str, Any]) -> dict[str, Any]:
        values = self._customer_payload(data, creating=False)
        now = self.clock()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM customers WHERE id = ?", (customer_id,)
            ).fetchone()
            if existing is None:
                raise NotFoundError("El cliente no existe.")
            if "code" in values:
                duplicate = conn.execute(
                    "SELECT 1 FROM customers WHERE code = ? AND id <> ?",
                    (values["code"], customer_id),
                ).fetchone()
                if duplicate:
                    raise ConflictError(f"Ya existe un cliente con el código {values['code']}.")
            assignments = ", ".join(f"{column} = ?" for column in values)
            params = list(values.values()) + [now, customer_id]
            conn.execute(
                f"UPDATE customers SET {assignments}, updated_at = ? WHERE id = ?", params
            )
        return self.get_customer(customer_id)

    def get_customer_account(self, customer_id: int) -> dict[str, Any]:
        customer = self.get_customer(customer_id)
        with self.db.read() as conn:
            movements = conn.execute(
                "SELECT * FROM customer_account_movements WHERE customer_id = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 1000",
                (customer_id,),
            ).fetchall()
        return {"customer": customer, "movements": [dict(row) for row in movements]}

    def record_credit_payment(self, customer_id: int, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("El abono debe ser un objeto.")
        unknown = set(data) - {"amount_cents", "method", "reference", "note"}
        if unknown:
            raise ValidationError("Hay campos de abono desconocidos: " + ", ".join(sorted(unknown)))
        amount = _integer(data.get("amount_cents"), "amount_cents", maximum=10**13)
        if amount < 1:
            raise ValidationError("El abono debe ser mayor que cero.")
        method = data.get("method", "cash")
        if method not in PAYMENT_METHODS or method == "credit":
            raise ValidationError("El abono debe usar efectivo, tarjeta, Clave, Yappy, ACH o transferencia.")
        note = _text(data.get("note", ""), "note", max_length=240, required=False)
        capture = self.payment_gateway.capture(
            method=method, total_cents=amount, reference=data.get("reference")
        )
        now = self.clock()
        with self.db.transaction() as conn:
            customer = conn.execute(
                "SELECT * FROM customers WHERE id = ?", (customer_id,)
            ).fetchone()
            if customer is None:
                raise NotFoundError("El cliente no existe.")
            balance = customer["balance_cents"]
            if balance <= 0:
                raise ValidationError("El cliente no tiene saldo pendiente por cobrar.")
            if amount > balance:
                raise ValidationError(
                    "El abono no puede ser mayor que el saldo pendiente.",
                    details={"balance_cents": balance, "amount_cents": amount},
                )
            if capture.reference and method in DUPLICATE_CHECKED_RAILS:
                duplicate = conn.execute(
                    "SELECT s.folio FROM sale_payments sp JOIN sales s ON s.id = sp.sale_id "
                    "WHERE sp.method = ? AND sp.reference = ? COLLATE NOCASE LIMIT 1",
                    (method, capture.reference),
                ).fetchone()
                if duplicate is None:
                    duplicate = conn.execute(
                        "SELECT 'abono' AS folio FROM credit_payments "
                        "WHERE method = ? AND reference = ? COLLATE NOCASE LIMIT 1",
                        (method, capture.reference),
                    ).fetchone()
                if duplicate is not None:
                    raise ConflictError(
                        f"La referencia {capture.reference} ya está registrada en {duplicate['folio']}.",
                        code="duplicate_payment_reference",
                    )
            new_balance = balance - amount
            cursor = conn.execute(
                "INSERT INTO credit_payments(customer_id, amount_cents, method, reference, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (customer_id, amount, capture.method, capture.reference, note, now),
            )
            payment_id = cursor.lastrowid
            conn.execute(
                "UPDATE customers SET balance_cents = ?, updated_at = ? WHERE id = ?",
                (new_balance, now, customer_id),
            )
            conn.execute(
                "INSERT INTO customer_account_movements(customer_id, kind, amount_cents, "
                "balance_after_cents, credit_payment_id, note, created_at) "
                "VALUES (?, 'payment', ?, ?, ?, ?, ?)",
                (customer_id, -amount, new_balance, payment_id, note, now),
            )
            if capture.method == "cash":
                self._add_cash_movement(
                    conn,
                    kind="credit_payment_cash",
                    amount_cents=amount,
                    reference_type="credit_payment",
                    reference_id=payment_id,
                    note=f"Abono {customer['code']}",
                    created_at=now,
                )
            payment = conn.execute(
                "SELECT * FROM credit_payments WHERE id = ?", (payment_id,)
            ).fetchone()
        return {"payment": dict(payment), "customer": self.get_customer(customer_id)}

    # --------------------------------------------------------------- cash shifts
    @staticmethod
    def _current_open_shift_id(conn: sqlite3.Connection) -> int | None:
        row = conn.execute(
            "SELECT id FROM cash_shifts WHERE status = 'open' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["id"] if row is not None else None

    def _add_cash_movement(
        self,
        conn: sqlite3.Connection,
        *,
        kind: str,
        amount_cents: int,
        reference_type: str | None,
        reference_id: int | None,
        note: str,
        created_at: str,
    ) -> None:
        conn.execute(
            "INSERT INTO cash_movements(shift_id, kind, amount_cents, reference_type, "
            "reference_id, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                self._current_open_shift_id(conn),
                kind,
                amount_cents,
                reference_type,
                reference_id,
                note,
                created_at,
            ),
        )

    def _shift_summary(
        self, conn: sqlite3.Connection, row: sqlite3.Row, *, with_movements: bool = True
    ) -> dict[str, Any]:
        shift = dict(row)
        movement_rows = conn.execute(
            "SELECT * FROM cash_movements WHERE shift_id = ? ORDER BY id DESC",
            (shift["id"],),
        ).fetchall()
        by_kind: dict[str, int] = {}
        tickets_with_cash = 0
        for movement in movement_rows:
            by_kind[movement["kind"]] = by_kind.get(movement["kind"], 0) + movement["amount_cents"]
            if (
                movement["kind"] == "sale_cash"
                and movement["reference_type"] == "sale"
                and movement["reference_id"] is not None
            ):
                tickets_with_cash += 1
        expected = shift["opening_cash_cents"] + sum(by_kind.values())
        shift["expected_cash_cents"] = expected
        shift["cash_summary"] = {
            "opening_cash_cents": shift["opening_cash_cents"],
            "sale_cash_cents": by_kind.get("sale_cash", 0),
            "sale_void_cash_cents": by_kind.get("sale_void_cash", 0),
            "credit_payment_cash_cents": by_kind.get("credit_payment_cash", 0),
            "cash_in_cents": by_kind.get("cash_in", 0),
            "cash_out_cents": by_kind.get("cash_out", 0),
            "expected_cash_cents": expected,
            "tickets_with_cash": tickets_with_cash,
        }
        if shift["status"] == "closed" and shift["difference_cents"] is not None:
            shift["difference_cents"] = shift["counted_cash_cents"] - expected
        if with_movements:
            shift["cash_movements"] = [dict(movement) for movement in movement_rows]
        return shift

    def get_shift(self, shift_id: int) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM cash_shifts WHERE id = ?", (shift_id,)).fetchone()
            if row is None:
                raise NotFoundError("El turno de caja no existe.")
            return self._shift_summary(conn, row)

    def get_current_shift(self) -> dict[str, Any] | None:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM cash_shifts WHERE status = 'open' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            return self._shift_summary(conn, row)

    def list_shifts(self, *, limit: int = 50) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValidationError("limit debe ser un entero entre 1 y 200.")
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM cash_shifts ORDER BY opened_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._shift_summary(conn, row, with_movements=False) for row in rows]

    def open_shift(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("La apertura de caja debe ser un objeto.")
        unknown = set(data) - {"register_name", "opening_cash_cents", "opening_note"}
        if unknown:
            raise ValidationError("Hay campos de apertura desconocidos: " + ", ".join(sorted(unknown)))
        register_name = _text(
            data.get("register_name", "Caja 1"), "register_name", max_length=60, required=False
        ) or "Caja 1"
        opening_cash = _integer(
            data.get("opening_cash_cents"), "opening_cash_cents", maximum=10**13
        )
        if opening_cash < 0:
            raise ValidationError("El fondo inicial no puede ser negativo.")
        opening_note = _text(
            data.get("opening_note", ""), "opening_note", max_length=240, required=False
        )
        now = self.clock()
        with self.db.transaction() as conn:
            current = conn.execute(
                "SELECT id FROM cash_shifts WHERE status = 'open' LIMIT 1"
            ).fetchone()
            if current is not None:
                raise ConflictError(
                    "Ya hay un turno de caja abierto. Ciérralo antes de abrir otro.",
                    code="shift_already_open",
                )
            cursor = conn.execute(
                "INSERT INTO cash_shifts(register_name, status, opening_cash_cents, "
                "opened_at, opening_note) VALUES (?, 'open', ?, ?, ?)",
                (register_name, opening_cash, now, opening_note),
            )
            shift_id = cursor.lastrowid
        return self.get_shift(shift_id)

    def close_shift(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("El cierre de caja debe ser un objeto.")
        unknown = set(data) - {"counted_cash_cents", "closing_note"}
        if unknown:
            raise ValidationError("Hay campos de cierre desconocidos: " + ", ".join(sorted(unknown)))
        counted = _integer(data.get("counted_cash_cents"), "counted_cash_cents", maximum=10**13)
        if counted < 0:
            raise ValidationError("El efectivo contado no puede ser negativo.")
        closing_note = _text(
            data.get("closing_note", ""), "closing_note", max_length=240, required=False
        )
        now = self.clock()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM cash_shifts WHERE status = 'open' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row is None:
                raise ConflictError("No hay un turno de caja abierto para cerrar.", code="no_open_shift")
            expected = int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount_cents), 0) FROM cash_movements WHERE shift_id = ?",
                    (row["id"],),
                ).fetchone()[0]
            ) + row["opening_cash_cents"]
            difference = counted - expected
            conn.execute(
                "UPDATE cash_shifts SET status = 'closed', closed_at = ?, expected_cash_cents = ?, "
                "counted_cash_cents = ?, difference_cents = ?, closing_note = ? WHERE id = ?",
                (now, expected, counted, difference, closing_note, row["id"]),
            )
            shift_id = row["id"]
        return self.get_shift(shift_id)

    def record_cash_movement(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("El movimiento de caja debe ser un objeto.")
        unknown = set(data) - {"kind", "amount_cents", "note"}
        if unknown:
            raise ValidationError("Hay campos de movimiento desconocidos: " + ", ".join(sorted(unknown)))
        kind = data.get("kind")
        if kind not in ("cash_in", "cash_out"):
            raise ValidationError("El tipo de movimiento debe ser cash_in o cash_out.")
        amount = _integer(data.get("amount_cents"), "amount_cents", maximum=10**13)
        if amount < 1:
            raise ValidationError("El importe del movimiento debe ser mayor que cero.")
        note = _text(data.get("note"), "note", max_length=240)
        if len(note) < 3:
            raise ValidationError("Explica el motivo del movimiento (mínimo 3 caracteres).")
        now = self.clock()
        with self.db.transaction() as conn:
            shift_id = self._current_open_shift_id(conn)
            if shift_id is None:
                raise ConflictError(
                    "Abre un turno de caja antes de registrar ingresos o egresos.",
                    code="no_open_shift",
                )
            signed = amount if kind == "cash_in" else -amount
            cursor = conn.execute(
                "INSERT INTO cash_movements(shift_id, kind, amount_cents, reference_type, "
                "reference_id, note, created_at) VALUES (?, ?, ?, 'manual', NULL, ?, ?)",
                (shift_id, kind, signed, note, now),
            )
            movement_id = cursor.lastrowid
            movement = conn.execute(
                "SELECT * FROM cash_movements WHERE id = ?", (movement_id,)
            ).fetchone()
        return {"movement": dict(movement), "shift": self.get_current_shift()}

    # ------------------------------------------------------------------ products
    @staticmethod
    def _product_dict(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["active"] = bool(item["active"])
        item["tax_assumed"] = bool(item.get("tax_assumed", 0))
        item["low_stock"] = bool(item["active"] and item["stock"] <= item["min_stock"])
        return item

    @staticmethod
    def _product_sql() -> str:
        return (
            "SELECT p.id, p.sku, p.name, p.category_id, c.name AS category_name, "
            "p.price_cents, p.cost_cents, p.stock, p.min_stock, p.tax_code, p.tax_assumed, p.active, "
            "p.created_at, p.updated_at "
            "FROM products p LEFT JOIN categories c ON c.id = p.category_id "
        )

    def get_product(self, product_id: int) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute(self._product_sql() + "WHERE p.id = ?", (product_id,)).fetchone()
        if row is None:
            raise NotFoundError("El producto no existe.")
        return self._product_dict(row)

    def _check_category(self, conn: sqlite3.Connection, category_id: Any) -> int | None:
        if category_id in (None, ""):
            return None
        if isinstance(category_id, bool) or not isinstance(category_id, int):
            raise ValidationError("category_id debe ser un entero o null.")
        exists = conn.execute("SELECT 1 FROM categories WHERE id = ?", (category_id,)).fetchone()
        if exists is None:
            raise ValidationError("La categoría seleccionada no existe.")
        return category_id

    def list_products(
        self,
        *,
        query: str = "",
        category_id: int | None = None,
        low_stock: bool = False,
        include_inactive: bool = False,
    ) -> list[dict[str, Any]]:
        sql = self._product_sql() + "WHERE 1 = 1 "
        params: list[Any] = []
        query = (query or "").strip()
        if query:
            sql += "AND (p.name LIKE ? ESCAPE '\\' OR p.sku LIKE ? ESCAPE '\\') "
            pattern = _like_pattern(query)
            params.extend([pattern, pattern])
        if category_id is not None:
            sql += "AND p.category_id = ? "
            params.append(category_id)
        if not include_inactive:
            sql += "AND p.active = 1 "
        if low_stock:
            sql += "AND p.active = 1 AND p.stock <= p.min_stock "
        sql += (
            "ORDER BY p.active DESC, "
            "CASE WHEN p.stock <= p.min_stock THEN 0 ELSE 1 END, "
            "p.name COLLATE NOCASE"
        )
        with self.db.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._product_dict(row) for row in rows]

    def _product_values(self, data: dict[str, Any], *, creating: bool) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("El producto debe ser un objeto.")
        allowed = {
            "sku",
            "name",
            "category_id",
            "price_cents",
            "cost_cents",
            "stock",
            "min_stock",
            "tax_code",
            "active",
        }
        unknown = set(data) - allowed
        if unknown:
            raise ValidationError("Hay campos desconocidos: " + ", ".join(sorted(unknown)))
        settings = self.get_settings()

        def required_field(key: str) -> Any:
            if key not in data:
                raise ValidationError(f"Falta el campo {key}.")
            return data[key]

        values: dict[str, Any] = {}
        if creating:
            values["sku"] = _text(required_field("sku"), "sku", max_length=80)
            values["name"] = _text(required_field("name"), "name", max_length=160)
            values["price_cents"] = _integer(
                required_field("price_cents"), "price_cents", maximum=10**13
            )
            values["cost_cents"] = _integer(
                data.get("cost_cents", 0), "cost_cents", maximum=10**13
            )
            values["stock"] = _integer(data.get("stock", 0), "stock", maximum=10**9)
            values["min_stock"] = _integer(
                data.get("min_stock", settings["low_stock_default"]),
                "min_stock",
                maximum=10**9,
            )
            values["tax_code"] = _tax_code_value(data.get("tax_code", "01"))
            values["tax_assumed"] = 0
            values["active"] = 1 if data.get("active", True) else 0
            if not isinstance(data.get("active", True), (bool, int)):
                raise ValidationError("active debe ser verdadero o falso.")
        else:
            for key in ("sku", "name"):
                if key in data:
                    values[key] = _text(
                        data[key], key, max_length=80 if key == "sku" else 160
                    )
            if "price_cents" in data:
                values["price_cents"] = _integer(
                    data["price_cents"], "price_cents", maximum=10**13
                )
            if "cost_cents" in data:
                values["cost_cents"] = _integer(
                    data["cost_cents"], "cost_cents", maximum=10**13
                )
            if "min_stock" in data:
                values["min_stock"] = _integer(
                    data["min_stock"], "min_stock", maximum=10**9
                )
            if "tax_code" in data:
                values["tax_code"] = _tax_code_value(data["tax_code"])
                values["tax_assumed"] = 0
            if "active" in data:
                if not isinstance(data["active"], (bool, int)):
                    raise ValidationError("active debe ser verdadero o falso.")
                values["active"] = 1 if data["active"] else 0
        if "category_id" in data:
            values["category_id"] = data["category_id"]
        return values

    def create_product(self, data: dict[str, Any]) -> dict[str, Any]:
        values = self._product_values(data, creating=True)
        now = self.clock()
        try:
            with self.db.transaction() as conn:
                values["category_id"] = self._check_category(conn, values.get("category_id"))
                cursor = conn.execute(
                    "INSERT INTO products(sku, name, category_id, price_cents, cost_cents, "
                    "stock, min_stock, tax_code, tax_assumed, active, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        values["sku"],
                        values["name"],
                        values.get("category_id"),
                        values["price_cents"],
                        values["cost_cents"],
                        values["stock"],
                        values["min_stock"],
                        values["tax_code"],
                        values["tax_assumed"],
                        values["active"],
                        now,
                        now,
                    ),
                )
                product_id = cursor.lastrowid
                if values["stock"] != 0:
                    conn.execute(
                        "INSERT INTO inventory_movements(product_id, delta, reason, "
                        "reference_type, reference_id, note, created_at) "
                        "VALUES (?, ?, 'initial', 'manual', NULL, ?, ?)",
                        (product_id, values["stock"], "Existencia inicial", now),
                    )
        except sqlite3.IntegrityError as exc:
            raise ConflictError("Ya existe un producto con ese código/SKU.") from exc
        return self.get_product(int(product_id))

    def update_product(self, product_id: int, data: dict[str, Any]) -> dict[str, Any]:
        if isinstance(data, dict) and "stock" in data:
            raise ValidationError(
                "La existencia no se edita aquí; usa un ajuste de inventario."
            )
        values = self._product_values(data, creating=False)
        if not values:
            return self.get_product(product_id)
        try:
            with self.db.transaction() as conn:
                existing = conn.execute(
                    "SELECT id, category_id FROM products WHERE id = ?", (product_id,)
                ).fetchone()
                if existing is None:
                    raise NotFoundError("El producto no existe.")
                if "category_id" in values:
                    values["category_id"] = self._check_category(
                        conn, values.get("category_id")
                    )
                values["updated_at"] = self.clock()
                assignments = ", ".join(f"{column} = ?" for column in values)
                params = [*values.values(), product_id]
                conn.execute(f"UPDATE products SET {assignments} WHERE id = ?", params)
        except sqlite3.IntegrityError as exc:
            raise ConflictError("Ya existe un producto con ese código/SKU.") from exc
        return self.get_product(product_id)

    def adjust_stock(self, product_id: int, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("El ajuste debe ser un objeto.")
        has_target = "target_stock" in data
        has_delta = "delta" in data
        if has_target and has_delta:
            raise ValidationError("Envía target_stock o delta, no ambos.")
        if not has_target and not has_delta:
            raise ValidationError("Indica la nueva existencia en target_stock.")
        target_stock: int | None = None
        delta: int | None = None
        if has_target:
            target_stock = _integer(data.get("target_stock"), "target_stock", maximum=10**9)
        else:
            delta = _integer(data.get("delta"), "delta", minimum=-10**9, maximum=10**9)
            assert delta is not None
            if delta == 0:
                raise ValidationError("El ajuste debe ser distinto de cero.")
        reason = data.get("reason")
        if not isinstance(reason, str) or reason not in MANUAL_STOCK_REASONS:
            raise ValidationError(
                "La razón debe ser restock, adjustment, loss, return u other."
            )
        note = _text(data.get("note", ""), "note", max_length=240, required=False)
        now = self.clock()
        with self.db.transaction() as conn:
            product = conn.execute(
                "SELECT id, stock, active FROM products WHERE id = ?", (product_id,)
            ).fetchone()
            if product is None:
                raise NotFoundError("El producto no existe.")
            if target_stock is not None:
                # Compute the delta inside the write transaction so a stale browser tab
                # cannot turn an absolute count into the wrong final balance.
                delta = target_stock - product["stock"]
                if delta == 0:
                    raise ValidationError("La existencia ya coincide con la cantidad indicada.")
            assert delta is not None
            new_stock = product["stock"] + delta
            # The negative-stock setting is only for sales; manual counts stay non-negative.
            if new_stock < 0:
                raise InsufficientStockError(
                    "El ajuste dejaría la existencia en negativo.",
                    details={"available": product["stock"], "requested_delta": delta},
                )
            conn.execute(
                "UPDATE products SET stock = ?, updated_at = ? WHERE id = ?",
                (new_stock, now, product_id),
            )
            conn.execute(
                "INSERT INTO inventory_movements(product_id, delta, reason, "
                "reference_type, reference_id, note, created_at) "
                "VALUES (?, ?, ?, 'manual', NULL, ?, ?)",
                (product_id, delta, reason, note, now),
            )
        return self.get_product(product_id)

    # --------------------------------------------------------------------- sales
    def _validate_sale_items(self, raw_items: Any) -> list[tuple[int, int]]:
        if not isinstance(raw_items, list) or not raw_items:
            raise ValidationError("Agrega al menos un producto al cobro.")
        if len(raw_items) > 200:
            raise ValidationError("Una venta no puede tener más de 200 líneas.")
        quantities: dict[int, int] = {}
        for index, item in enumerate(raw_items, start=1):
            if not isinstance(item, dict):
                raise ValidationError(f"La línea {index} no es válida.")
            product_id = item.get("product_id")
            if isinstance(product_id, bool) or not isinstance(product_id, int):
                raise ValidationError(f"La línea {index} tiene un producto inválido.")
            quantity = _integer(
                item.get("quantity"), f"cantidad de la línea {index}", maximum=100_000
            )
            if quantity < 1:
                raise ValidationError(f"La cantidad de la línea {index} debe ser al menos 1.")
            quantities[product_id] = quantities.get(product_id, 0) + quantity
            if quantities[product_id] > 100_000:
                raise ValidationError("La cantidad total de un producto es demasiado grande.")
        return list(quantities.items())

    def _prepare_sale_payments(
        self, data: dict[str, Any], total: int
    ) -> list[dict[str, Any]]:
        """Normalize one or more tenders into captured payment lines.

        A sale can combine rails (for example cash + Yappy + store credit).
        Each line records the amount applied to the ticket; a cash line also
        records how much cash was tendered so the sale-level change is correct.
        """

        raw = data.get("payments")
        entries: list[dict[str, Any]] = []
        if raw is None:
            method = data.get("payment_method")
            if method not in PAYMENT_METHODS:
                raise ValidationError(
                    "El método de pago debe ser cash, card, clave, yappy, ach, transfer o credit."
                )
            if total == 0:
                return []
            if method == "cash":
                tendered = _integer(data.get("paid_cents"), "paid_cents", maximum=10**13)
                if tendered < total:
                    raise InsufficientPaymentError(
                        "El efectivo recibido no cubre el total.",
                        details={"total_cents": total, "paid_cents": tendered},
                    )
                entries.append(
                    {
                        "method": "cash",
                        "amount_cents": total,
                        "tendered_cents": tendered,
                        "reference": None,
                    }
                )
            elif method == "credit":
                entries.append(
                    {
                        "method": "credit",
                        "amount_cents": total,
                        "tendered_cents": total,
                        "reference": None,
                    }
                )
            else:
                entries.append(
                    {
                        "method": method,
                        "amount_cents": total,
                        "tendered_cents": total,
                        "reference": data.get("payment_reference"),
                    }
                )
        else:
            if not isinstance(raw, list) or not 1 <= len(raw) <= 10:
                raise ValidationError("La venta debe tener entre 1 y 10 líneas de pago.")
            if total == 0:
                raise ValidationError("Una venta sin total no necesita líneas de pago.")
            seen: set[str] = set()
            for index, item in enumerate(raw, start=1):
                if not isinstance(item, dict):
                    raise ValidationError(f"La línea de pago {index} no es válida.")
                unknown = set(item) - {
                    "method",
                    "amount_cents",
                    "tendered_cents",
                    "reference",
                }
                if unknown:
                    raise ValidationError(
                        f"La línea de pago {index} tiene campos desconocidos: "
                        + ", ".join(sorted(unknown))
                    )
                method = item.get("method")
                if method not in PAYMENT_METHODS:
                    raise ValidationError(f"La línea de pago {index} tiene un método inválido.")
                if method in seen:
                    raise ValidationError(
                        f"Usa una sola línea por método de pago; {method} está repetido."
                    )
                seen.add(method)
                amount = _integer(
                    item.get("amount_cents"),
                    f"amount_cents de la línea de pago {index}",
                    maximum=10**13,
                )
                if amount < 1:
                    raise ValidationError(
                        f"El importe de la línea de pago {index} debe ser mayor que cero."
                    )
                if method == "cash":
                    tendered = _integer(
                        item.get("tendered_cents", amount),
                        f"tendered_cents de la línea de pago {index}",
                        maximum=10**13,
                    )
                    if tendered < amount:
                        raise InsufficientPaymentError(
                            "El efectivo recibido no cubre su porción del total.",
                            details={"cash_due_cents": amount, "cash_tendered_cents": tendered},
                        )
                else:
                    tendered = amount
                entries.append(
                    {
                        "method": method,
                        "amount_cents": amount,
                        "tendered_cents": tendered,
                        "reference": item.get("reference"),
                    }
                )
            applied = sum(entry["amount_cents"] for entry in entries)
            if applied != total:
                raise ValidationError(
                    "La suma de las formas de pago debe ser igual al total.",
                    details={"total_cents": total, "applied_cents": applied},
                    code="payment_total_mismatch",
                )

        captured: list[dict[str, Any]] = []
        for entry in entries:
            capture = self.payment_gateway.capture(
                method=entry["method"],
                total_cents=entry["amount_cents"],
                reference=entry["reference"],
            )
            captured.append({**entry, "method": capture.method, "reference": capture.reference})
        return captured

    def create_sale(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("La venta debe ser un objeto.")
        items = self._validate_sale_items(data.get("items"))
        discount = _integer(data.get("discount_cents", 0), "discount_cents", maximum=10**13)
        settings = self.get_settings()
        now = self.clock()
        product_ids = [product_id for product_id, _ in items]
        placeholders = ",".join("?" for _ in product_ids)
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT id, sku, name, price_cents, cost_cents, stock, tax_code, tax_assumed, active "
                f"FROM products WHERE id IN ({placeholders})",
                product_ids,
            ).fetchall()
            products = {row["id"]: row for row in rows}
            missing = [pid for pid in product_ids if pid not in products]
            if missing:
                raise NotFoundError(
                    "Uno o más productos ya no existen.",
                    details={"product_ids": missing},
                    code="product_not_found",
                )
            inactive = [pid for pid in product_ids if not products[pid]["active"]]
            if inactive:
                raise ConflictError(
                    "Uno o más productos están archivados.",
                    details={"product_ids": inactive},
                    code="product_inactive",
                )
            short: list[dict[str, Any]] = []
            if not settings["allow_negative_stock"]:
                for product_id, quantity in items:
                    product = products[product_id]
                    if product["stock"] < quantity:
                        short.append(
                            {
                                "product_id": product_id,
                                "sku": product["sku"],
                                "name": product["name"],
                                "available": product["stock"],
                                "requested": quantity,
                            }
                        )
            if short:
                names = ", ".join(item["name"] for item in short[:3])
                raise InsufficientStockError(
                    f"Existencia insuficiente para: {names}.",
                    details={"items": short},
                )
            lines: list[dict[str, Any]] = []
            for product_id, quantity in items:
                product = products[product_id]
                line_total = product["price_cents"] * quantity
                lines.append(
                    {
                        "product_id": product_id,
                        "sku": product["sku"],
                        "name": product["name"],
                        "unit_price_cents": product["price_cents"],
                        "unit_cost_cents": product["cost_cents"],
                        "quantity": quantity,
                        "tax_code": product["tax_code"],
                        "tax_assumed": product["tax_assumed"],
                        "line_total_cents": line_total,
                    }
                )
            subtotal = sum(line["line_total_cents"] for line in lines)
            if discount > subtotal:
                raise ValidationError(
                    "El descuento no puede ser mayor que el subtotal.",
                    details={"subtotal_cents": subtotal, "discount_cents": discount},
                )
            total = subtotal - discount
            entries = self._prepare_sale_payments(data, total)
            credit_total = sum(
                entry["amount_cents"] for entry in entries if entry["method"] == "credit"
            )
            cash_applied = sum(
                entry["amount_cents"] for entry in entries if entry["method"] == "cash"
            )
            if total > 0:
                cash_tendered = sum(
                    entry["tendered_cents"] for entry in entries if entry["method"] == "cash"
                )
                change = cash_tendered - cash_applied
                paid = (
                    sum(
                        entry["amount_cents"]
                        for entry in entries
                        if entry["method"] != "credit"
                    )
                    + change
                )
            else:
                legacy_payment = data.get("payment_method") or "cash"
                if legacy_payment == "cash":
                    paid = _integer(data.get("paid_cents", 0), "paid_cents", maximum=10**13)
                else:
                    paid = 0
                change = paid if legacy_payment == "cash" else 0

            customer_id = data.get("customer_id")
            customer = None
            new_balance = None
            if customer_id is not None:
                if isinstance(customer_id, bool) or not isinstance(customer_id, int):
                    raise ValidationError("customer_id debe ser un entero.")
                customer = conn.execute(
                    "SELECT * FROM customers WHERE id = ?", (customer_id,)
                ).fetchone()
                if customer is None:
                    raise NotFoundError(
                        "El cliente seleccionado no existe.", code="customer_not_found"
                    )
                if not customer["active"]:
                    raise ConflictError(
                        "El cliente seleccionado está inactivo.", code="customer_inactive"
                    )
            if credit_total > 0:
                if customer is None:
                    raise ValidationError(
                        "Selecciona un cliente para cobrar a crédito.",
                        code="customer_required",
                    )
                new_balance = customer["balance_cents"] + credit_total
                if new_balance > customer["credit_limit_cents"]:
                    raise CreditLimitError(
                        "El cliente no tiene crédito suficiente para esta venta.",
                        details={
                            "customer_id": customer["id"],
                            "balance_cents": customer["balance_cents"],
                            "credit_limit_cents": customer["credit_limit_cents"],
                            "sale_credit_cents": credit_total,
                        },
                    )
            # Manual capture is local. A live network gateway must not be placed
            # inside this write transaction: use a pending intent/idempotency key
            # and capture outside SQLite, then finalize and reconcile.
            for entry in entries:
                if entry["reference"] and entry["method"] in DUPLICATE_CHECKED_RAILS:
                    duplicate = conn.execute(
                        "SELECT s.folio FROM sale_payments sp JOIN sales s ON s.id = sp.sale_id "
                        "WHERE sp.method = ? AND sp.reference = ? COLLATE NOCASE LIMIT 1",
                        (entry["method"], entry["reference"]),
                    ).fetchone()
                    if duplicate is not None:
                        raise ConflictError(
                            f"La referencia {entry['reference']} ya está registrada en la venta {duplicate['folio']}.",
                            code="duplicate_payment_reference",
                        )
            next_id = conn.execute(
                "SELECT COALESCE(MAX(id), 0) + 1 FROM sales"
            ).fetchone()[0]
            folio = f"V-{next_id:06d}"
            if entries:
                primary_method = entries[0]["method"]
                legacy_class = LEGACY_PAYMENT_CLASS[primary_method]
                rail = primary_method if len(entries) == 1 else "mixed"
                legacy_reference = entries[0]["reference"] if len(entries) == 1 else ""
            else:
                primary_method = data.get("payment_method") or "cash"
                legacy_class = LEGACY_PAYMENT_CLASS[primary_method]
                rail = primary_method
                legacy_reference = data.get("payment_reference") or ""
            conn.execute(
                "INSERT INTO sales(id, folio, created_at, subtotal_cents, discount_cents, "
                "total_cents, paid_cents, change_cents, payment_method, payment_rail, "
                "payment_reference, customer_id, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed')",
                (
                    next_id,
                    folio,
                    now,
                    subtotal,
                    discount,
                    total,
                    paid,
                    change,
                    legacy_class,
                    rail,
                    legacy_reference,
                    customer_id,
                ),
            )
            for entry in entries:
                conn.execute(
                    "INSERT INTO sale_payments(sale_id, method, amount_cents, "
                    "tendered_cents, reference, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        next_id,
                        entry["method"],
                        entry["amount_cents"],
                        entry["tendered_cents"],
                        entry["reference"],
                        now,
                    ),
                )
            for line in lines:
                conn.execute(
                    "INSERT INTO sale_items(sale_id, product_id, sku, name, unit_price_cents, "
                    "unit_cost_cents, quantity, tax_code, tax_assumed, line_total_cents) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        next_id,
                        line["product_id"],
                        line["sku"],
                        line["name"],
                        line["unit_price_cents"],
                        line["unit_cost_cents"],
                        line["quantity"],
                        line["tax_code"],
                        line["tax_assumed"],
                        line["line_total_cents"],
                    ),
                )
                conn.execute(
                    "UPDATE products SET stock = stock - ?, updated_at = ? WHERE id = ?",
                    (line["quantity"], now, line["product_id"]),
                )
                conn.execute(
                    "INSERT INTO inventory_movements(product_id, delta, reason, "
                    "reference_type, reference_id, note, created_at) "
                    "VALUES (?, ?, 'sale', 'sale', ?, ?, ?)",
                    (
                        line["product_id"],
                        -line["quantity"],
                        next_id,
                        f"Venta {folio}",
                        now,
                    ),
                )
            if credit_total > 0 and customer is not None:
                assert new_balance is not None
                conn.execute(
                    "UPDATE customers SET balance_cents = ?, updated_at = ? WHERE id = ?",
                    (new_balance, now, customer["id"]),
                )
                conn.execute(
                    "INSERT INTO customer_account_movements(customer_id, kind, amount_cents, "
                    "balance_after_cents, sale_id, note, created_at) "
                    "VALUES (?, 'charge', ?, ?, ?, ?, ?)",
                    (
                        customer["id"],
                        credit_total,
                        new_balance,
                        next_id,
                        f"Venta {folio}",
                        now,
                    ),
                )
            if cash_applied > 0:
                self._add_cash_movement(
                    conn,
                    kind="sale_cash",
                    amount_cents=cash_applied,
                    reference_type="sale",
                    reference_id=next_id,
                    note=f"Venta {folio}",
                    created_at=now,
                )
        return self.get_sale(next_id)

    def _sale_base_query(self) -> str:
        return (
            "SELECT s.*, COALESCE((SELECT SUM(si.quantity) FROM sale_items si "
            "WHERE si.sale_id = s.id), 0) AS units_count, "
            "COALESCE((SELECT COUNT(*) FROM sale_items si WHERE si.sale_id = s.id), 0) "
            "AS line_count, "
            "(SELECT c.name FROM customers c WHERE c.id = s.customer_id) AS customer_name, "
            "(SELECT c.code FROM customers c WHERE c.id = s.customer_id) AS customer_code "
            "FROM sales s "
        )

    @staticmethod
    def _sale_dict(row: sqlite3.Row) -> dict[str, Any]:
        sale = dict(row)
        # payment_method is the rail the cashier chose (yappy, clave, ...).
        # The legacy settlement class stays in the payment_rail/payment_method columns
        # only for database compatibility.
        sale["payment_method"] = sale.get("payment_rail") or sale["payment_method"]
        return sale

    def list_sales(
        self,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        from_date = _date_filter(from_date, "from")
        to_date = _date_filter(to_date, "to")
        if from_date and to_date and from_date > to_date:
            raise ValidationError("La fecha inicial no puede ser posterior a la final.")
        sql = self._sale_base_query() + "WHERE 1 = 1 "
        params: list[Any] = []
        if from_date:
            sql += "AND date(s.created_at, 'localtime') >= ? "
            params.append(from_date)
        if to_date:
            sql += "AND date(s.created_at, 'localtime') <= ? "
            params.append(to_date)
        if status:
            if status not in ("completed", "voided"):
                raise ValidationError("status debe ser completed o voided.")
            sql += "AND s.status = ? "
            params.append(status)
        sql += "ORDER BY s.created_at DESC, s.id DESC LIMIT 500"
        with self.db.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._sale_dict(row) for row in rows]

    def get_sale(self, sale_id: int) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute(
                self._sale_base_query() + "WHERE s.id = ?", (sale_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("La venta no existe.")
            items = conn.execute(
                "SELECT si.*, p.active AS product_active FROM sale_items si "
                "LEFT JOIN products p ON p.id = si.product_id "
                "WHERE si.sale_id = ? ORDER BY si.id",
                (sale_id,),
            ).fetchall()
            payments = conn.execute(
                "SELECT method, amount_cents, tendered_cents, reference "
                "FROM sale_payments WHERE sale_id = ? ORDER BY id",
                (sale_id,),
            ).fetchall()
        sale = self._sale_dict(row)
        sale["items"] = []
        for item in items:
            entry = dict(item)
            entry["tax_assumed"] = bool(entry.get("tax_assumed", 0))
            sale["items"].append(entry)
        sale["payments"] = [dict(payment) for payment in payments]
        sale["profit_cents"] = (
            sum(
                (item["unit_price_cents"] - item["unit_cost_cents"]) * item["quantity"]
                for item in sale["items"]
            )
            - sale["discount_cents"]
        )
        return sale

    def get_fiscal_readiness(self) -> dict[str, Any]:
        return fiscal_readiness(self.get_settings())

    def fiscal_draft(self, sale_id: int) -> dict[str, Any]:
        sale = self.get_sale(sale_id)
        if sale["status"] == "voided":
            raise ConflictError(
                "Una venta cancelada no se puede preparar para facturación.",
                code="sale_not_fiscalizable",
            )
        if any(item.get("tax_assumed") for item in sale["items"]):
            raise ConflictError(
                "La clasificación de ITBMS de esta venta es anterior a la revisión fiscal. "
                "Revisa los productos y registra una venta nueva; no se inventará una tasa.",
                code="tax_classification_review_required",
            )
        return build_fiscal_draft(sale, self.get_settings(), self.clock())

    @staticmethod
    def verify_yappy_ipn(
        secret_key_base64: str,
        order_id: str,
        status: str,
        domain: str,
        received_hash: str,
    ) -> bool:
        """Expose Banco General's documented Yappy IPN signature verification."""

        return verify_yappy_ipn_hash(
            secret_key_base64, order_id, status, domain, received_hash
        )

    def void_sale(self, sale_id: int, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("La cancelación debe ser un objeto.")
        reason = _text(data.get("reason"), "reason", max_length=240)
        if len(reason) < 3:
            raise ValidationError("Explica el motivo de cancelación (mínimo 3 caracteres).")
        now = self.clock()
        with self.db.transaction() as conn:
            sale = conn.execute(
                "SELECT id, folio, status, total_cents, customer_id FROM sales WHERE id = ?",
                (sale_id,),
            ).fetchone()
            if sale is None:
                raise NotFoundError("La venta no existe.")
            if sale["status"] == "voided":
                raise ConflictError("La venta ya está cancelada.", code="sale_already_voided")
            items = conn.execute(
                "SELECT product_id, quantity FROM sale_items WHERE sale_id = ?", (sale_id,)
            ).fetchall()
            for item in items:
                conn.execute(
                    "UPDATE products SET stock = stock + ?, updated_at = ? WHERE id = ?",
                    (item["quantity"], now, item["product_id"]),
                )
                conn.execute(
                    "INSERT INTO inventory_movements(product_id, delta, reason, "
                    "reference_type, reference_id, note, created_at) "
                    "VALUES (?, ?, 'sale_void', 'sale', ?, ?, ?)",
                    (
                        item["product_id"],
                        item["quantity"],
                        sale_id,
                        f"Cancelación {sale['folio']}: {reason}",
                        now,
                    ),
                )
            conn.execute(
                "UPDATE sales SET status = 'voided', voided_at = ?, void_reason = ? "
                "WHERE id = ?",
                (now, reason, sale_id),
            )
            credit_total = conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM sale_payments "
                "WHERE sale_id = ? AND method = 'credit'",
                (sale_id,),
            ).fetchone()[0]
            if credit_total > 0 and sale["customer_id"] is not None:
                customer = conn.execute(
                    "SELECT id, balance_cents FROM customers WHERE id = ?",
                    (sale["customer_id"],),
                ).fetchone()
                if customer is not None:
                    new_balance = customer["balance_cents"] - credit_total
                    conn.execute(
                        "UPDATE customers SET balance_cents = ?, updated_at = ? WHERE id = ?",
                        (new_balance, now, customer["id"]),
                    )
                    conn.execute(
                        "INSERT INTO customer_account_movements(customer_id, kind, amount_cents, "
                        "balance_after_cents, sale_id, note, created_at) "
                        "VALUES (?, 'charge_reversal', ?, ?, ?, ?, ?)",
                        (
                            customer["id"],
                            -credit_total,
                            new_balance,
                            sale_id,
                            f"Cancelación venta {sale['folio']}: {reason}",
                            now,
                        ),
                    )
            cash_paid = conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM sale_payments "
                "WHERE sale_id = ? AND method = 'cash'",
                (sale_id,),
            ).fetchone()[0]
            if cash_paid > 0:
                self._add_cash_movement(
                    conn,
                    kind="sale_void_cash",
                    amount_cents=-cash_paid,
                    reference_type="sale",
                    reference_id=sale_id,
                    note=f"Cancelación {sale['folio']}: {reason}",
                    created_at=now,
                )
        return self.get_sale(sale_id)

    # ------------------------------------------------------------------- reports
    def summary(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> dict[str, Any]:
        from_date = _date_filter(from_date, "from")
        to_date = _date_filter(to_date, "to")
        local_today = datetime.now().astimezone().date().isoformat()
        if not from_date and not to_date:
            from_date = to_date = local_today
        elif from_date and not to_date:
            to_date = from_date
        elif to_date and not from_date:
            from_date = to_date
        assert from_date and to_date
        if from_date > to_date:
            raise ValidationError("La fecha inicial no puede ser posterior a la final.")
        where = (
            "WHERE s.status = 'completed' "
            "AND date(s.created_at, 'localtime') >= ? "
            "AND date(s.created_at, 'localtime') <= ?"
        )
        with self.db.read() as conn:
            totals = conn.execute(
                "SELECT COUNT(*) AS tickets, COALESCE(SUM(s.total_cents), 0) AS revenue_cents, "
                "COALESCE(SUM(s.subtotal_cents), 0) AS subtotal_cents, "
                "COALESCE(SUM(s.discount_cents), 0) AS discounts_cents, "
                "COALESCE(SUM((SELECT COALESCE(SUM("
                "si.line_total_cents - si.unit_cost_cents * si.quantity), 0) "
                "FROM sale_items si WHERE si.sale_id = s.id) - s.discount_cents), 0) "
                "AS profit_cents FROM sales s " + where,
                (from_date, to_date),
            ).fetchone()
            by_payment = conn.execute(
                "SELECT sp.method AS payment_method, COUNT(*) AS tickets, "
                "COALESCE(SUM(sp.amount_cents), 0) AS total_cents "
                "FROM sale_payments sp JOIN sales s ON s.id = sp.sale_id "
                + where
                + " GROUP BY sp.method",
                (from_date, to_date),
            ).fetchall()
            top_rows = conn.execute(
                "SELECT si.sale_id, si.product_id, COALESCE(p.sku, si.sku) AS sku, "
                "COALESCE(p.name, si.name) AS name, si.quantity, si.line_total_cents, "
                "s.subtotal_cents, s.discount_cents "
                "FROM sale_items si JOIN sales s ON s.id = si.sale_id "
                "LEFT JOIN products p ON p.id = si.product_id " + where + " "
                "ORDER BY si.sale_id, si.id",
                (from_date, to_date),
            ).fetchall()
            voided = conn.execute(
                "SELECT COUNT(*) AS count FROM sales s WHERE s.status = 'voided' "
                "AND date(s.created_at, 'localtime') >= ? "
                "AND date(s.created_at, 'localtime') <= ?",
                (from_date, to_date),
            ).fetchone()["count"]
            low = conn.execute(
                "SELECT COUNT(*) AS count FROM products "
                "WHERE active = 1 AND stock <= min_stock"
            ).fetchone()["count"]
        tickets = totals["tickets"]
        # Allocate each ticket's discount across its lines by largest remainder.
        # Top-product revenue then adds up exactly to net sales revenue.
        by_sale: dict[int, list[sqlite3.Row]] = {}
        for row in top_rows:
            by_sale.setdefault(row["sale_id"], []).append(row)
        top_stats: dict[int, dict[str, Any]] = {}
        for lines in by_sale.values():
            subtotal = lines[0]["subtotal_cents"]
            discount = lines[0]["discount_cents"]
            allocations = allocate_discount_cents(
                subtotal, discount, [line["line_total_cents"] for line in lines]
            )
            for line, allocated_discount in zip(lines, allocations):
                entry = top_stats.setdefault(
                    line["product_id"],
                    {
                        "product_id": line["product_id"],
                        "sku": line["sku"],
                        "name": line["name"],
                        "units": 0,
                        "revenue_cents": 0,
                    },
                )
                entry["units"] += line["quantity"]
                entry["revenue_cents"] += line["line_total_cents"] - allocated_discount
        top = sorted(
            top_stats.values(),
            key=lambda item: (-item["units"], -item["revenue_cents"], item["name"].casefold()),
        )[:10]
        return {
            "from": from_date,
            "to": to_date,
            "tickets": tickets,
            "average_ticket_cents": (
                (2 * totals["revenue_cents"] + tickets) // (2 * tickets) if tickets else 0
            ),
            "revenue_cents": totals["revenue_cents"],
            "subtotal_cents": totals["subtotal_cents"],
            "discounts_cents": totals["discounts_cents"],
            "profit_cents": totals["profit_cents"],
            "voided_count": voided,
            "low_stock_count": low,
            "by_payment": [
                {
                    "method": row["payment_method"],
                    "tickets": row["tickets"],
                    "total_cents": row["total_cents"],
                }
                for row in by_payment
            ],
            "top_products": top,
        }

    # ------------------------------------------------------------- CSV importing
    def import_products_csv(self, text: str) -> dict[str, Any]:
        settings = self.get_settings()
        rows = parse_products_csv(text, default_min_stock=settings["low_stock_default"])
        now = self.clock()
        inserted = updated = unchanged = 0
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id, sku, name, category_id, price_cents, cost_cents, stock, "
                "min_stock, tax_code, tax_assumed, active FROM products"
            ).fetchall()
            by_sku = {row["sku"].casefold(): dict(row) for row in existing}
            categories = {
                row["name"].casefold(): row["id"]
                for row in conn.execute("SELECT id, name FROM categories").fetchall()
            }
            for row in rows:
                category_id = None
                if row.category:
                    key = row.category.casefold()
                    if key not in categories:
                        cursor = conn.execute(
                            "INSERT INTO categories(name) VALUES (?)", (row.category,)
                        )
                        categories[key] = cursor.lastrowid
                    category_id = categories[key]
                current = by_sku.get(row.sku.casefold())
                if current is None:
                    minimum = (
                        row.min_stock
                        if row.min_stock is not None
                        else settings["low_stock_default"]
                    )
                    stock = row.stock or 0
                    tax_code = row.tax_code or "01"
                    tax_assumed = 0 if row.tax_code is not None else 1
                    cursor = conn.execute(
                        "INSERT INTO products(sku, name, category_id, price_cents, "
                        "cost_cents, stock, min_stock, tax_code, tax_assumed, active, "
                        "created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                        (
                            row.sku,
                            row.name,
                            category_id,
                            row.price_cents,
                            row.cost_cents,
                            stock,
                            minimum,
                            tax_code,
                            tax_assumed,
                            now,
                            now,
                        ),
                    )
                    if stock:
                        conn.execute(
                            "INSERT INTO inventory_movements(product_id, delta, reason, "
                            "reference_type, reference_id, note, created_at) "
                            "VALUES (?, ?, 'import', 'import', NULL, ?, ?)",
                            (cursor.lastrowid, stock, "Importación CSV", now),
                        )
                    by_sku[row.sku.casefold()] = {
                        "id": cursor.lastrowid,
                        "sku": row.sku,
                        "name": row.name,
                        "category_id": category_id,
                        "price_cents": row.price_cents,
                        "cost_cents": row.cost_cents,
                        "stock": stock,
                        "min_stock": minimum,
                        "tax_code": tax_code,
                        "tax_assumed": tax_assumed,
                        "active": 1,
                    }
                    inserted += 1
                else:
                    new_values = {
                        "name": row.name,
                        "category_id": category_id
                        if row.category is not None
                        else current["category_id"],
                        "price_cents": row.price_cents,
                        "cost_cents": row.cost_cents,
                    }
                    changed = any(current[key] != value for key, value in new_values.items())
                    if row.min_stock is not None and current["min_stock"] != row.min_stock:
                        new_values["min_stock"] = row.min_stock
                        changed = True
                    if row.tax_code is not None and (
                        current["tax_code"] != row.tax_code or current["tax_assumed"]
                    ):
                        new_values["tax_code"] = row.tax_code
                        new_values["tax_assumed"] = 0
                        changed = True
                    stock_delta = 0
                    if row.stock is not None and current["stock"] != row.stock:
                        new_values["stock"] = row.stock
                        stock_delta = row.stock - current["stock"]
                        changed = True
                    if changed:
                        new_values["updated_at"] = now
                        assignments = ", ".join(f"{key} = ?" for key in new_values)
                        conn.execute(
                            f"UPDATE products SET {assignments} WHERE id = ?",
                            [*new_values.values(), current["id"]],
                        )
                        if stock_delta:
                            conn.execute(
                                "INSERT INTO inventory_movements(product_id, delta, reason, "
                                "reference_type, reference_id, note, created_at) "
                                "VALUES (?, ?, 'import', 'import', NULL, ?, ?)",
                                (
                                    current["id"],
                                    stock_delta,
                                    "Importación CSV",
                                    now,
                                ),
                            )
                        for key, value in new_values.items():
                            if key != "updated_at":
                                current[key] = value
                        updated += 1
                    else:
                        unchanged += 1
        return {
            "inserted": inserted,
            "updated": updated,
            "unchanged": unchanged,
            "total": len(rows),
        }

    def export_products_csv(self) -> str:
        rows = self.list_products(include_inactive=True)
        return products_to_csv(rows)

    # ----------------------------------------------------------------------- misc
    def backup(self, output: str | Path | None = None) -> Path:
        return self.db.backup(output)

    def seed_demo(self) -> dict[str, Any]:
        with self.db.read() as conn:
            count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        if count:
            return {"created": 0, "message": "La base ya contiene productos."}
        categories: dict[str, int] = {}
        for name in ("Abarrotes", "Bebidas", "Lácteos", "Limpieza", "Botanas"):
            categories[name] = self.create_category({"name": name})["id"]
        demo = [
            ("7500000000011", "Arroz súper 1 kg", "Abarrotes", 2850, 2200, 24, 6),
            ("7500000000028", "Frijol negro 1 kg", "Abarrotes", 3200, 2450, 18, 5),
            ("7500000000035", "Aceite vegetal 900 ml", "Abarrotes", 4150, 3420, 12, 4),
            ("7500000000042", "Azúcar estándar 1 kg", "Abarrotes", 2790, 2250, 20, 6),
            ("7500000000059", "Agua natural 1.5 L", "Bebidas", 1800, 1250, 36, 12),
            ("7500000000066", "Refresco de cola 600 ml", "Bebidas", 2200, 1680, 24, 8),
            ("7500000000073", "Jugo de naranja 1 L", "Bebidas", 3850, 3050, 9, 4),
            ("7500000000080", "Leche entera 1 L", "Lácteos", 2750, 2310, 16, 6),
            ("7500000000097", "Yogur natural 900 g", "Lácteos", 3650, 2920, 8, 4),
            ("7500000000103", "Detergente en polvo 1 kg", "Limpieza", 5690, 4620, 10, 3),
            ("7500000000110", "Jabón de barras 250 g", "Limpieza", 2150, 1590, 15, 5),
            ("7500000000127", "Papas fritas 45 g", "Botanas", 1900, 1320, 28, 10),
        ]
        for sku, name, category, price, cost, stock, minimum in demo:
            self.create_product(
                {
                    "sku": sku,
                    "name": name,
                    "category_id": categories[category],
                    "price_cents": price,
                    "cost_cents": cost,
                    "stock": stock,
                    "min_stock": minimum,
                }
            )
        return {"created": len(demo), "message": "Productos de demostración agregados."}
