from __future__ import annotations

import csv
import io
import shutil
import sqlite3
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from puntolibre.db import Database
from puntolibre.errors import (
    ConflictError,
    ImportValidationError,
    InsufficientPaymentError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from puntolibre.service import POSService

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        # Avoid tempfile's restrictive Windows ACL: it can block SQLite WAL files.
        self.workdir = PROJECT_ROOT / ".test-work" / uuid.uuid4().hex
        self.workdir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.db_path = self.workdir / "puntolibre.db"
        self.db = Database(self.db_path)
        self.now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.service = POSService(self.db, clock=lambda: self.now)
        self.today = datetime.now().astimezone().date().isoformat()

    def product(
        self,
        sku: str = "A-001",
        name: str = "Producto de prueba",
        price: int = 1000,
        cost: int = 600,
        stock: int = 10,
        minimum: int = 2,
        category_id: int | None = None,
    ) -> dict:
        return self.service.create_product(
            {
                "sku": sku,
                "name": name,
                "price_cents": price,
                "cost_cents": cost,
                "stock": stock,
                "min_stock": minimum,
                "category_id": category_id,
            }
        )

    def sale(self, *items: tuple[int, int], **overrides) -> dict:
        payload = {
            "items": [{"product_id": product_id, "quantity": quantity} for product_id, quantity in items],
            "payment_method": "cash",
            "paid_cents": 100_000,
            "discount_cents": 0,
        }
        payload.update(overrides)
        if payload.get("payment_method", "cash") != "cash" and "payment_reference" not in payload:
            payload["payment_reference"] = "REF-PRUEBA"
        return self.service.create_sale(payload)

    # --------------------------------------------------------------- products
    def test_product_lifecycle_and_initial_movement(self) -> None:
        category = self.service.create_category({"name": "Abarrotes"})
        product = self.product(category_id=category["id"], stock=12)
        self.assertEqual(product["stock"], 12)
        self.assertEqual(product["category_name"], "Abarrotes")
        self.assertFalse(product["low_stock"])
        self.assertTrue(product["active"])
        with self.db.read() as conn:
            movement = conn.execute("SELECT * FROM inventory_movements").fetchone()
        self.assertEqual(movement["delta"], 12)
        self.assertEqual(movement["reason"], "initial")
        self.assertEqual(self.service.list_categories()[0]["product_count"], 1)

    def test_duplicate_sku_is_case_insensitive(self) -> None:
        self.product(sku="ABC-1")
        with self.assertRaises(ConflictError):
            self.product(sku="abc-1")

    def test_product_validation(self) -> None:
        with self.assertRaises(ValidationError):
            self.product(sku="", name="Sin código")
        with self.assertRaises(ValidationError):
            self.service.create_product(
                {"sku": "X", "name": "X", "price_cents": -1, "stock": 0}
            )
        with self.assertRaises(ValidationError):
            self.service.create_product(
                {"sku": "X", "name": "X", "price_cents": 100, "stock": 0, "category_id": 999}
            )
        with self.assertRaises(ValidationError):
            self.service.update_product(999, {"stock": 5})

    def test_update_product_cannot_bypass_stock_audit(self) -> None:
        product = self.product(stock=4)
        with self.assertRaises(ValidationError):
            self.service.update_product(product["id"], {"stock": 99})
        changed = self.service.update_product(product["id"], {"name": "Nuevo nombre", "price_cents": 1500})
        self.assertEqual(changed["name"], "Nuevo nombre")
        self.assertEqual(changed["price_cents"], 1500)
        self.assertEqual(changed["stock"], 4)
        archived = self.service.update_product(product["id"], {"active": False})
        self.assertFalse(archived["active"])
        self.assertEqual(self.service.list_products(), [])
        self.assertEqual(len(self.service.list_products(include_inactive=True)), 1)

    def test_manual_stock_movements_and_negative_guard(self) -> None:
        product = self.product(stock=5, minimum=2)
        after = self.service.adjust_stock(
            product["id"], {"delta": -3, "reason": "loss", "note": "Paquete roto"}
        )
        self.assertEqual(after["stock"], 2)
        self.assertTrue(after["low_stock"])
        with self.assertRaises(InsufficientStockError):
            self.service.adjust_stock(product["id"], {"delta": -3, "reason": "loss"})
        self.assertEqual(self.service.get_product(product["id"])["stock"], 2)
        with self.assertRaises(ValidationError):
            self.service.adjust_stock(product["id"], {"delta": 0, "reason": "adjustment"})
        with self.assertRaises(ValidationError):
            self.service.adjust_stock(product["id"], {"delta": 1, "reason": "sale"})
        self.service.update_settings({"allow_negative_stock": True})
        with self.assertRaises(InsufficientStockError):
            self.service.adjust_stock(product["id"], {"delta": -10, "reason": "adjustment"})

    def test_target_stock_is_absolute_and_resists_a_stale_cached_count(self) -> None:
        product = self.product(stock=12)
        self.sale((product["id"], 2), paid_cents=2000)
        self.assertEqual(self.service.get_product(product["id"])["stock"], 10)
        # A second tab that still remembers stock=12 asks for target 12 while stock is
        # already 10. A cached-delta implementation would end at 10; an absolute target
        # must end at 12.
        updated = self.service.adjust_stock(
            product["id"], {"target_stock": 12, "reason": "adjustment", "note": "Conteo físico"}
        )
        self.assertEqual(updated["stock"], 12)
        with self.db.read() as conn:
            last = conn.execute(
                "SELECT delta, reason, note FROM inventory_movements ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual((last["delta"], last["reason"], last["note"]), (2, "adjustment", "Conteo físico"))
        with self.assertRaises(ValidationError):
            self.service.adjust_stock(product["id"], {"target_stock": 12, "reason": "adjustment"})
        with self.assertRaises(ValidationError):
            self.service.adjust_stock(
                product["id"], {"target_stock": 9, "delta": 1, "reason": "adjustment"}
            )
        with self.assertRaises(ValidationError):
            self.service.adjust_stock(product["id"], {"reason": "adjustment"})
        with self.assertRaises(ValidationError):
            self.service.adjust_stock(product["id"], {"target_stock": -1, "reason": "adjustment"})

    # ------------------------------------------------------------------ sales
    def test_cash_sale_with_discount_updates_stock_and_reports(self) -> None:
        a = self.product("A", "Arroz", price=1000, cost=600, stock=5)
        b = self.product("B", "Bebida", price=250, cost=100, stock=3)
        sale = self.sale((a["id"], 2), (b["id"], 1), discount_cents=250, paid_cents=5000)
        self.assertEqual(sale["folio"], "V-000001")
        self.assertEqual(sale["subtotal_cents"], 2250)
        self.assertEqual(sale["discount_cents"], 250)
        self.assertEqual(sale["total_cents"], 2000)
        self.assertEqual(sale["paid_cents"], 5000)
        self.assertEqual(sale["change_cents"], 3000)
        self.assertEqual(sale["profit_cents"], 700)
        self.assertEqual(sale["status"], "completed")
        self.assertEqual(self.service.get_product(a["id"])["stock"], 3)
        self.assertEqual(self.service.get_product(b["id"])["stock"], 2)
        with self.db.read() as conn:
            movements = conn.execute(
                "SELECT product_id, delta, reason, reference_id FROM inventory_movements "
                "WHERE reason = 'sale' ORDER BY product_id"
            ).fetchall()
        self.assertEqual([(m["product_id"], m["delta"], m["reason"], m["reference_id"]) for m in movements],
                         [(a["id"], -2, "sale", sale["id"]), (b["id"], -1, "sale", sale["id"])])
        report = self.service.summary(self.today, self.today)
        self.assertEqual(report["tickets"], 1)
        self.assertEqual(report["revenue_cents"], 2000)
        self.assertEqual(report["discounts_cents"], 250)
        self.assertEqual(report["profit_cents"], 700)
        self.assertEqual(report["average_ticket_cents"], 2000)
        self.assertEqual(report["top_products"][0]["units"], 2)
        top_by_sku = {row["sku"]: row for row in report["top_products"]}
        self.assertEqual(top_by_sku["A"]["revenue_cents"], 1778)
        self.assertEqual(top_by_sku["B"]["revenue_cents"], 222)
        self.assertEqual(sum(row["revenue_cents"] for row in report["top_products"]), report["revenue_cents"])
        self.assertEqual(report["by_payment"], [{"method": "cash", "tickets": 1, "total_cents": 2000}])

    def test_average_ticket_rounds_half_up_with_integer_math(self) -> None:
        a = self.product("A", price=100, cost=0, stock=2)
        b = self.product("B", price=1, cost=0, stock=2)
        self.sale((a["id"], 1), paid_cents=100)
        self.sale((b["id"], 1), paid_cents=1)
        report = self.service.summary(self.today, self.today)
        self.assertEqual(report["tickets"], 2)
        self.assertEqual(report["revenue_cents"], 101)
        self.assertEqual(report["average_ticket_cents"], 51)

    def test_sale_rejects_insufficient_stock_atomically(self) -> None:
        a = self.product("A", stock=2)
        b = self.product("B", stock=1)
        with self.assertRaises(InsufficientStockError) as caught:
            self.sale((a["id"], 2), (b["id"], 2))
        self.assertEqual(caught.exception.details["items"][0]["sku"], "B")
        self.assertEqual(self.service.get_product(a["id"])["stock"], 2)
        self.assertEqual(self.service.get_product(b["id"])["stock"], 1)
        self.assertEqual(self.service.list_sales(), [])
        with self.db.read() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sale_items").fetchone()[0], 0)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM inventory_movements WHERE reason='sale'").fetchone()[0],
                0,
            )

    def test_cash_payment_validation_rolls_back(self) -> None:
        product = self.product(price=1000, stock=5)
        with self.assertRaises(InsufficientPaymentError):
            self.sale((product["id"], 1), paid_cents=500)
        with self.assertRaises(ValidationError):
            self.sale((product["id"], 1), paid_cents=None)
        with self.assertRaises(ValidationError):
            self.sale((product["id"], 1), discount_cents=1001, paid_cents=1000)
        self.assertEqual(self.service.get_product(product["id"])["stock"], 5)
        self.assertEqual(self.service.list_sales(), [])

    def test_card_and_transfer_sales_use_exact_total(self) -> None:
        product = self.product(price=1250, stock=10)
        card = self.sale((product["id"], 1), payment_method="card", paid_cents=999999)
        self.assertEqual(card["paid_cents"], 1250)
        self.assertEqual(card["change_cents"], 0)
        transfer = self.sale((product["id"], 1), payment_method="transfer", paid_cents=None)
        self.assertEqual(transfer["paid_cents"], 1250)
        self.assertEqual(self.service.get_product(product["id"])["stock"], 8)
        with self.assertRaises(ValidationError):
            self.sale((product["id"], 1), payment_method="cheque")

    def test_duplicate_cart_lines_are_merged(self) -> None:
        product = self.product(stock=10)
        sale = self.sale((product["id"], 2), (product["id"], 3), paid_cents=5000)
        self.assertEqual(len(sale["items"]), 1)
        self.assertEqual(sale["items"][0]["quantity"], 5)
        self.assertEqual(sale["subtotal_cents"], 5000)
        self.assertEqual(self.service.get_product(product["id"])["stock"], 5)

    def test_archived_product_cannot_be_sold(self) -> None:
        product = self.product(stock=5)
        self.service.update_product(product["id"], {"active": False})
        with self.assertRaises(ConflictError):
            self.sale((product["id"], 1))
        with self.assertRaises(NotFoundError):
            self.sale((99999, 1))
        with self.assertRaises(ValidationError):
            self.sale()
        with self.assertRaises(ValidationError):
            self.sale((product["id"], 0))

    def test_allow_negative_sales_setting(self) -> None:
        product = self.product(stock=1)
        self.service.update_settings({"allow_negative_stock": True})
        sale = self.sale((product["id"], 3), paid_cents=3000)
        self.assertEqual(sale["total_cents"], 3000)
        self.assertEqual(self.service.get_product(product["id"])["stock"], -2)

    def test_void_restores_stock_excludes_reports_and_cannot_repeat(self) -> None:
        a = self.product("A", stock=5)
        sale = self.sale((a["id"], 2), paid_cents=2000)
        self.assertEqual(self.service.get_product(a["id"])["stock"], 3)
        voided = self.service.void_sale(sale["id"], {"reason": "Cobro duplicado"})
        self.assertEqual(voided["status"], "voided")
        self.assertEqual(voided["void_reason"], "Cobro duplicado")
        self.assertEqual(self.service.get_product(a["id"])["stock"], 5)
        with self.assertRaises(ConflictError):
            self.service.void_sale(sale["id"], {"reason": "Otra vez"})
        self.assertEqual(self.service.get_product(a["id"])["stock"], 5)
        report = self.service.summary(self.today, self.today)
        self.assertEqual(report["tickets"], 0)
        self.assertEqual(report["revenue_cents"], 0)
        self.assertEqual(report["profit_cents"], 0)
        self.assertEqual(report["voided_count"], 1)
        self.assertEqual(len(self.service.list_sales(status="voided")), 1)
        self.assertEqual(self.service.list_sales(status="completed"), [])
        with self.assertRaises(ValidationError):
            self.service.void_sale(sale["id"], {"reason": ""})
        with self.assertRaises(NotFoundError):
            self.service.void_sale(9999, {"reason": "No existe"})
        with self.db.read() as conn:
            reasons = [r[0] for r in conn.execute("SELECT reason FROM inventory_movements ORDER BY id")]
        self.assertEqual(reasons, ["initial", "sale", "sale_void"])

    def test_sale_history_filters_and_date_validation(self) -> None:
        a = self.product(sku="A", stock=10)
        sale = self.sale((a["id"], 1), paid_cents=1000)
        self.assertEqual(len(self.service.list_sales(from_date=self.today, to_date=self.today)), 1)
        self.assertEqual(self.service.list_sales(from_date="2099-01-01", to_date="2099-01-02"), [])
        with self.assertRaises(ValidationError):
            self.service.list_sales(from_date="17-12-2026")
        with self.assertRaises(ValidationError):
            self.service.list_sales(from_date="2026-12-18", to_date="2026-12-17")
        self.assertEqual(self.service.get_sale(sale["id"])["items"][0]["sku"], "A")
        self.assertEqual(self.service.get_sale(sale["id"])["line_count"], 1)

    # -------------------------------------------------------------------- CSV
    def test_csv_import_aliases_bom_semicolon_and_categories(self) -> None:
        text = (
            "\ufeffcodigo;descripcion;departamento;pventa;pcosto;dinventario;dinvminimo\r\n"
            "A1;Arroz súper;Abarrotes;$28.50;$22.00;10;3\r\n"
            "B2;Jugo, naranja;Bebidas;20,50;15,25;4;1\r\n"
        )
        result = self.service.import_products_csv(text)
        self.assertEqual(result, {"inserted": 2, "updated": 0, "unchanged": 0, "total": 2})
        a = self.service.list_products(query="A1")[0]
        self.assertEqual(a["price_cents"], 2850)
        self.assertEqual(a["cost_cents"], 2200)
        self.assertEqual(a["stock"], 10)
        self.assertEqual(a["min_stock"], 3)
        self.assertEqual(a["category_name"], "Abarrotes")
        b = self.service.list_products(query="Jugo")[0]
        self.assertEqual(b["price_cents"], 2050)
        self.assertEqual(b["cost_cents"], 1525)
        self.assertEqual(b["category_name"], "Bebidas")
        with self.db.read() as conn:
            reasons = [r[0] for r in conn.execute("SELECT reason FROM inventory_movements ORDER BY id")]
        self.assertEqual(reasons, ["import", "import"])

    def test_csv_upsert_is_idempotent_and_audits_stock_delta(self) -> None:
        header = "sku,nombre,categoria,precio,costo,existencia,minimo\n"
        first = header + "A1,Arroz,Abarrotes,28.50,22.00,10,3\n"
        self.service.import_products_csv(first)
        again = self.service.import_products_csv(first)
        self.assertEqual(again, {"inserted": 0, "updated": 0, "unchanged": 1, "total": 1})
        changed = header + "A1,Arroz,Abarrotes,30.00,22.00,7,2\n"
        result = self.service.import_products_csv(changed)
        self.assertEqual(result, {"inserted": 0, "updated": 1, "unchanged": 0, "total": 1})
        product = self.service.list_products()[0]
        self.assertEqual(product["stock"], 7)
        self.assertEqual(product["price_cents"], 3000)
        self.assertEqual(product["min_stock"], 2)
        with self.db.read() as conn:
            movements = conn.execute(
                "SELECT delta, reason FROM inventory_movements ORDER BY id"
            ).fetchall()
        self.assertEqual([(m["delta"], m["reason"]) for m in movements], [(10, "import"), (-3, "import")])

    def test_csv_duplicate_skus_update_the_same_product_in_file_order(self) -> None:
        header = "sku,nombre,precio,costo,existencia,minimo\n"
        text = (
            header
            + "A1,Primera captura,20.00,10.00,10,3\n"
            + "a1,Segunda captura,29.00,15.00,8,1\n"
            + "A1,Segunda captura,29.00,15.00,8,1\n"
        )
        result = self.service.import_products_csv(text)
        self.assertEqual(result, {"inserted": 1, "updated": 1, "unchanged": 1, "total": 3})
        products = self.service.list_products()
        self.assertEqual(len(products), 1)
        self.assertEqual(products[0]["name"], "Segunda captura")
        self.assertEqual(products[0]["price_cents"], 2900)
        self.assertEqual(products[0]["stock"], 8)
        with self.db.read() as conn:
            movements = conn.execute(
                "SELECT delta, reason FROM inventory_movements ORDER BY id"
            ).fetchall()
        self.assertEqual([(m["delta"], m["reason"]) for m in movements], [(10, "import"), (-2, "import")])

    def test_csv_integer_columns_reject_decimal_commas_instead_of_scaling_by_ten(self) -> None:
        text = (
            'sku,nombre,precio,costo,existencia,minimo\n'
            'A1,Arroz,28.50,22.00,"1,5","1,2"\n'
        )
        with self.assertRaises(ImportValidationError) as caught:
            self.service.import_products_csv(text)
        self.assertEqual(len(caught.exception.details), 1)
        self.assertEqual(caught.exception.details[0]["line"], 2)
        message = caught.exception.details[0]["message"]
        self.assertIn("existencia", message)
        self.assertIn("mínimo", message)
        self.assertEqual(self.service.list_products(include_inactive=True), [])
        # A real thousands separator is still accepted.
        rows = self.service.import_products_csv(
            "sku,nombre,precio,existencia\nA2,Arroz,28.50,\"1,000\"\n"
        )
        self.assertEqual(rows["inserted"], 1)
        self.assertEqual(self.service.list_products()[0]["stock"], 1000)

    def test_csv_extreme_amounts_and_oversized_fields_are_validation_errors(self) -> None:
        huge_amount = "9" * 200
        with self.assertRaises(ImportValidationError) as caught:
            self.service.import_products_csv(f"sku,nombre,precio\nA1,Arroz,{huge_amount}\n")
        self.assertEqual(caught.exception.details[0]["line"], 2)
        self.assertIn("rango", caught.exception.details[0]["message"])
        huge_field = "x" * 200_000
        with self.assertRaises(ImportValidationError) as caught:
            self.service.import_products_csv(f"sku,nombre,precio\nA2,{huge_field},10.00\n")
        self.assertEqual(caught.exception.details[0]["line"], 2)
        self.assertIn("Fila CSV inválida", caught.exception.details[0]["message"])
        self.assertEqual(self.service.list_products(include_inactive=True), [])

    def test_csv_blank_category_clears_while_absent_category_column_preserves(self) -> None:
        category = self.service.create_category({"name": "Prueba"})
        product = self.product(category_id=category["id"])
        cleared = self.service.import_products_csv(
            "sku,nombre,categoria,precio,costo\nA-001,Producto de prueba,,10.00,6.00\n"
        )
        self.assertEqual(cleared["updated"], 1)
        self.assertIsNone(self.service.get_product(product["id"])["category_id"])
        self.service.update_product(product["id"], {"category_id": category["id"]})
        kept = self.service.import_products_csv(
            "sku,nombre,precio,costo\nA-001,Producto de prueba,10.00,6.00\n"
        )
        self.assertEqual(kept["unchanged"], 1)
        self.assertEqual(self.service.get_product(product["id"])["category_id"], category["id"])

    def test_csv_import_is_atomic_and_reports_exact_lines(self) -> None:
        header = "sku,nombre,precio,existencia\n"
        bad = header + "A1,Arroz,28.50,10\nA2,,20.00,4\nA3,Frijol,-3,2\n"
        with self.assertRaises(ImportValidationError) as caught:
            self.service.import_products_csv(bad)
        messages = [(e["line"], e["message"]) for e in caught.exception.details]
        self.assertEqual([line for line, _ in messages], [3, 4])
        self.assertEqual(self.service.list_products(include_inactive=True), [])
        with self.db.read() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0], 0)

    def test_csv_missing_headers_empty_and_row_limit(self) -> None:
        with self.assertRaises(ImportValidationError):
            self.service.import_products_csv("")
        with self.assertRaises(ImportValidationError):
            self.service.import_products_csv("codigo,descripcion\nA1,Arroz\n")
        with self.assertRaises(ImportValidationError):
            self.service.import_products_csv("sku,nombre,precio\n")

    def test_csv_export_has_bom_expected_headers_and_values(self) -> None:
        category = self.service.create_category({"name": "Lácteos"})
        product = self.product("L1", "Leche entera", price=2750, cost=2300, stock=6, category_id=category["id"])
        self.service.update_product(product["id"], {"active": False})
        exported = self.service.export_products_csv()
        self.assertTrue(exported.startswith("\ufeff"))
        rows = list(csv.reader(io.StringIO(exported.lstrip("\ufeff"))))
        self.assertEqual(rows[0], ["sku", "nombre", "categoria", "itbms", "precio", "costo", "existencia", "minimo", "activo"])
        self.assertEqual(rows[1][:8], ["L1", "Leche entera", "Lácteos", "01", "27.50", "23.00", "6", "2"])
        self.assertEqual(rows[1][8], "0")

    # --------------------------------------------------------------- settings
    def test_settings_round_trip_and_validation(self) -> None:
        defaults = self.service.get_settings()
        self.assertEqual(defaults["store_name"], "Mi tienda")
        self.assertFalse(defaults["allow_negative_stock"])
        updated = self.service.update_settings(
            {
                "store_name": "Abarrotes La Esquina",
                "store_address": "Calle Principal 10",
                "receipt_footer": "Vuelva pronto",
                "low_stock_default": 7,
                "allow_negative_stock": True,
            }
        )
        self.assertEqual(updated["store_name"], "Abarrotes La Esquina")
        self.assertEqual(updated["low_stock_default"], 7)
        self.assertTrue(updated["allow_negative_stock"])
        self.assertEqual(self.service.get_settings(), updated)
        with self.assertRaises(ValidationError):
            self.service.update_settings({"store_name": ""})
        with self.assertRaises(ValidationError):
            self.service.update_settings({"unknown": "x"})
        with self.assertRaises(ValidationError):
            self.service.update_settings({"low_stock_default": -1})
        with self.assertRaises(ValidationError):
            self.service.update_settings({"allow_negative_stock": "sí"})

    # ------------------------------------------------------------- backup/demo
    def test_backup_is_consistent_and_independent(self) -> None:
        product = self.product(stock=5)
        self.sale((product["id"], 2), paid_cents=2000)
        destination = self.service.backup()
        self.assertTrue(destination.exists())
        self.assertEqual(destination.parent.name, "backups")
        copy = sqlite3.connect(destination)
        try:
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(copy.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 1)
            self.assertEqual(copy.execute("SELECT stock FROM products").fetchone()[0], 3)
        finally:
            copy.close()
        explicit = self.workdir / "manual" / "copy.db"
        result = self.service.backup(explicit)
        self.assertEqual(result, explicit.resolve())
        self.assertTrue(explicit.exists())

    def test_demo_seed_is_idempotent(self) -> None:
        first = self.service.seed_demo()
        second = self.service.seed_demo()
        self.assertEqual(first["created"], 12)
        self.assertEqual(second["created"], 0)
        self.assertEqual(len(self.service.list_products()), 12)
        self.assertEqual(len(self.service.list_categories()), 5)

    def test_debug_like_sql_wildcards_are_literal_in_search(self) -> None:
        self.product("P-1", "Producto 100% natural")
        self.product("P-2", "Producto normal")
        self.assertEqual(len(self.service.list_products(query="100%")), 1)
        self.assertEqual(len(self.service.list_products(query="_")), 0)


if __name__ == "__main__":
    unittest.main()
