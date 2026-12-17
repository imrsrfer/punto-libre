from __future__ import annotations

import base64
import hashlib
import hmac
import json
import shutil
import sqlite3
import threading
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from puntolibre.db import Database
from puntolibre.errors import ConflictError, ImportValidationError, ValidationError
from puntolibre.fiscal import (
    allocate_discount_cents,
    build_fiscal_draft,
    fiscal_readiness,
    normalize_tax_code,
    split_tax_inclusive,
)
from puntolibre.payments import verify_yappy_ipn_hash
from puntolibre.server import make_server
from puntolibre.service import POSService

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class PanamaServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = PROJECT_ROOT / ".test-work" / uuid.uuid4().hex
        self.workdir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.db = Database(self.workdir / "panama.db")
        self.now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.service = POSService(self.db, clock=lambda: self.now)
        self.today = datetime.now().astimezone().date().isoformat()

    def product(self, sku: str, name: str, price: int, stock: int = 10, tax_code: str = "01") -> dict:
        return self.service.create_product(
            {
                "sku": sku,
                "name": name,
                "price_cents": price,
                "cost_cents": price // 2,
                "stock": stock,
                "min_stock": 1,
                "tax_code": tax_code,
            }
        )

    def test_panama_defaults_are_applied(self) -> None:
        settings = self.service.get_settings()
        self.assertEqual(settings["country_code"], "PA")
        self.assertEqual(settings["locale"], "es-PA")
        self.assertEqual(settings["currency_code"], "USD")
        self.assertEqual(settings["taxpayer_type"], "2")
        self.assertEqual(settings["dgi_environment"], "test")
        self.assertFalse(settings["dgi_certificate_ready"])
        self.assertFalse(settings["tax_classification_reviewed"])
        product = self.product("T1", "Producto", 100)
        self.assertEqual(product["tax_code"], "01")
        self.assertFalse(product["tax_assumed"])

    def test_unhashable_enum_inputs_are_validation_errors_not_500s(self) -> None:
        for payload in ({"dgi_environment": []}, {"taxpayer_type": {}}, {"taxpayer_type": ["2"]}):
            with self.assertRaises(ValidationError):
                self.service.update_settings(payload)
        product = self.product("T1", "Producto", 100)
        with self.assertRaises(ValidationError):
            self.service.adjust_stock(product["id"], {"delta": 1, "reason": []})

    def test_tax_code_aliases_and_validation(self) -> None:
        for raw, expected in (
            ("00", "00"),
            ("exento", "00"),
            ("0", "00"),
            ("7%", "01"),
            ("10", "02"),
            ("15%", "03"),
        ):
            self.assertEqual(normalize_tax_code(raw), expected)
        with self.assertRaises(ValueError):
            normalize_tax_code("12%")
        with self.assertRaises(ValidationError):
            self.service.create_product(
                {"sku": "BAD", "name": "Bad", "price_cents": 100, "tax_code": "99"}
            )
        product = self.product("T1", "Producto", 100, tax_code="00")
        self.assertEqual(product["tax_code"], "00")
        updated = self.service.update_product(product["id"], {"tax_code": "03"})
        self.assertEqual(updated["tax_code"], "03")

    def test_panama_payment_rails_require_references_and_split_reports(self) -> None:
        product = self.product("P1", "Arroz", 1000)
        yappy = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "yappy",
                "payment_reference": "YAPPY-778899",
            }
        )
        self.assertEqual(yappy["payment_method"], "yappy")
        self.assertEqual(yappy["payment_reference"], "YAPPY-778899")
        self.assertEqual(yappy["payment_rail"], "yappy")
        clave = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 2}],
                "payment_method": "clave",
                "payment_reference": "AUTH-123456",
            }
        )
        self.assertEqual(clave["payment_method"], "clave")
        self.assertEqual(clave["items"][0]["tax_code"], "01")
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id, payment_method, payment_rail, payment_reference FROM sales ORDER BY id"
            ).fetchall()
        self.assertEqual(
            [(row["payment_method"], row["payment_rail"], row["payment_reference"]) for row in rows],
            [
                ("transfer", "yappy", "YAPPY-778899"),
                ("card", "clave", "AUTH-123456"),
            ],
        )
        report = self.service.summary(self.today, self.today)
        by_method = {row["method"]: row for row in report["by_payment"]}
        self.assertEqual(by_method["yappy"]["total_cents"], 1000)
        self.assertEqual(by_method["clave"]["total_cents"], 2000)
        self.assertNotIn("transfer", by_method)
        self.assertNotIn("card", by_method)

    def test_duplicate_electronic_confirmation_references_are_rejected(self) -> None:
        product = self.product("P1", "Arroz", 1000)
        self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "yappy",
                "payment_reference": "YAPPY-UNIQUE-1",
            }
        )
        with self.assertRaises(ConflictError) as caught:
            self.service.create_sale(
                {
                    "items": [{"product_id": product["id"], "quantity": 1}],
                    "payment_method": "yappy",
                    "payment_reference": "yappy-unique-1",
                }
            )
        self.assertEqual(caught.exception.code, "duplicate_payment_reference")
        self.assertEqual(self.service.get_product(product["id"])["stock"], 9)
        self.assertEqual(len(self.service.list_sales()), 1)
        # The same text on a different rail is a different confirmation; card
        # approval codes are not forced unique because acquirers may reuse them.
        ach = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "ach",
                "payment_reference": "YAPPY-UNIQUE-1",
            }
        )
        self.assertEqual(ach["payment_method"], "ach")
        for expected_folio in ("V-000003", "V-000004"):
            card = self.service.create_sale(
                {
                    "items": [{"product_id": product["id"], "quantity": 1}],
                    "payment_method": "card",
                    "payment_reference": "AUTH-REUSED",
                }
            )
            self.assertEqual(card["folio"], expected_folio)

    def test_electronic_reference_validation(self) -> None:
        product = self.product("P1", "Arroz", 1000)
        for method in ("card", "clave", "yappy", "ach", "transfer"):
            with self.assertRaises(ValidationError) as caught:
                self.service.create_sale(
                    {
                        "items": [{"product_id": product["id"], "quantity": 1}],
                        "payment_method": method,
                        "payment_reference": "   ",
                    }
                )
            self.assertEqual(caught.exception.code, "payment_reference_required")
        with self.assertRaises(ValidationError):
            self.service.create_sale(
                {
                    "items": [{"product_id": product["id"], "quantity": 1}],
                    "payment_method": "yappy",
                    "payment_reference": "x" * 81,
                }
            )
        with self.assertRaises(ValidationError):
            self.service.create_sale(
                {
                    "items": [{"product_id": product["id"], "quantity": 1}],
                    "payment_method": "yappy",
                    "payment_reference": "bad\nline",
                }
            )
        self.assertEqual(self.service.get_product(product["id"])["stock"], 10)
        cash = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "cash",
                "paid_cents": 1000,
            }
        )
        self.assertEqual(cash["payment_method"], "cash")
        self.assertEqual(cash["payment_reference"], "")

    def test_yappy_official_ipn_hash_rule(self) -> None:
        secret_plain = "clave-de-prueba.segunda-parte"
        encoded = base64.b64encode(secret_plain.encode("utf-8")).decode("ascii")
        order_id = "ORD-20261217-01"
        status = "E"
        domain = "https://tienda.example.pa"
        expected = hmac.new(
            b"clave-de-prueba",
            f"{order_id}{status}{domain}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertTrue(verify_yappy_ipn_hash(encoded, order_id, status, domain, expected))
        self.assertTrue(verify_yappy_ipn_hash(encoded, order_id, status, domain, expected.upper()))
        self.assertFalse(verify_yappy_ipn_hash(encoded, order_id, "C", domain, expected))
        self.assertFalse(verify_yappy_ipn_hash(encoded, order_id, status, "https://evil.example", expected))
        self.assertFalse(verify_yappy_ipn_hash("no-es-base64", order_id, status, domain, expected))
        self.assertFalse(verify_yappy_ipn_hash(None, order_id, status, domain, expected))
        self.assertTrue(
            self.service.verify_yappy_ipn(encoded, order_id, status, domain, expected)
        )

    def test_tax_inclusive_split_and_discount_allocation_are_exact(self) -> None:
        self.assertEqual(split_tax_inclusive(107, "01"), (100, 7))
        self.assertEqual(split_tax_inclusive(1000, "02"), (909, 91))
        self.assertEqual(split_tax_inclusive(115, "03"), (100, 15))
        self.assertEqual(split_tax_inclusive(49, "00"), (49, 0))
        self.assertEqual(allocate_discount_cents(374, 10, [214, 110, 50]), [6, 3, 1])
        self.assertEqual(sum(allocate_discount_cents(999, 137, [333, 333, 333])), 137)
        with self.assertRaises(ValueError):
            allocate_discount_cents(100, 101, [100])

    def test_fiscal_readiness_and_draft_with_discount_and_mixed_itbms(self) -> None:
        default = self.service.get_fiscal_readiness()
        self.assertFalse(default["ready"])
        self.assertIn("ruc", default["missing"])
        self.assertIn("tax_classification_reviewed", default["missing"])
        configured = self.service.update_settings(
            {
                "store_name": "Abarrotes Panamá",
                "store_address": "Calle 50, Local 2",
                "store_phone": "507-6000-0000",
                "store_tax_id": "123456789",
                "ruc_dv": "12",
                "taxpayer_type": "2",
                "legal_name": "Abarrotes Panamá, S.A.",
                "fiscal_email": "fiscal@abarrotes.example.pa",
                "dgi_branch_code": "0000",
                "dgi_billing_point": "001",
                "dgi_environment": "test",
                "dgi_location_code": "08010101",
                "dgi_province": "Panamá",
                "dgi_district": "Panamá",
                "dgi_corregimiento": "Curundú",
                "dgi_pac_provider": "PAC de prueba",
                "dgi_pac_endpoint": "https://pac.example.pa/recepcion",
                "dgi_certificate_ready": True,
                "tax_classification_reviewed": True,
            }
        )
        self.assertEqual(configured["country_code"], "PA")
        ready = self.service.get_fiscal_readiness()
        self.assertTrue(ready["ready"], ready["missing"])
        self.assertEqual(ready["missing"], [])
        a = self.product("A", "Producto gravado 7%", 107, tax_code="01")
        b = self.product("B", "Producto gravado 10%", 110, tax_code="02")
        c = self.product("C", "Producto exento", 50, tax_code="00")
        sale = self.service.create_sale(
            {
                "items": [
                    {"product_id": a["id"], "quantity": 2},
                    {"product_id": b["id"], "quantity": 1},
                    {"product_id": c["id"], "quantity": 1},
                ],
                "payment_method": "yappy",
                "payment_reference": "YAPPY-REF-01",
                "discount_cents": 10,
            }
        )
        self.assertEqual(sale["total_cents"], 364)
        draft = self.service.fiscal_draft(sale["id"])
        self.assertEqual(draft["schema"], "puntolibre.panama-dgi-draft/v1")
        self.assertFalse(draft["official_document"])
        self.assertIsNone(draft["document"]["number"])
        self.assertIsNone(draft["document"]["cufe"])
        self.assertEqual(draft["document"]["environment"], "test")
        self.assertEqual(draft["payment"]["method"], "yappy")
        self.assertEqual(draft["payment"]["reference"], "YAPPY-REF-01")
        self.assertEqual([item["allocated_discount_cents"] for item in draft["items"]], [6, 3, 1])
        self.assertEqual([item["tax_code"] for item in draft["items"]], ["01", "02", "00"])
        self.assertEqual(
            [item["net_before_tax_cents"] for item in draft["items"]], [194, 97, 49]
        )
        self.assertEqual([item["itbms_cents"] for item in draft["items"]], [14, 10, 0])
        self.assertEqual(draft["totals"]["net_before_tax_cents"], 340)
        self.assertEqual(draft["totals"]["itbms_cents"], 24)
        self.assertEqual(draft["totals"]["total_cents"], 364)
        self.assertEqual(draft["items"][0]["unit_price_before_tax"], "0.970000")
        self.assertTrue(draft["adapter"]["ready"])
        self.assertEqual(draft["adapter"]["missing"], [])
        with self.db.transaction() as conn:
            # The draft must be reproducible without changing sale or stock.
            before = conn.execute("SELECT total_cents, status FROM sales WHERE id = ?", (sale["id"],)).fetchone()
        self.assertEqual((before["total_cents"], before["status"]), (364, "completed"))

    def test_voided_sale_has_no_fiscal_draft(self) -> None:
        product = self.product("A", "Producto", 107)
        sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "cash",
                "paid_cents": 107,
            }
        )
        self.service.void_sale(sale["id"], {"reason": "Prueba de cancelación"})
        with self.assertRaises(ConflictError) as caught:
            self.service.fiscal_draft(sale["id"])
        self.assertEqual(caught.exception.code, "sale_not_fiscalizable")
        with self.assertRaises(ValueError):
            build_fiscal_draft({**sale, "status": "voided"}, self.service.get_settings(), self.now)

    def test_fiscal_readiness_reports_invalid_endpoint_and_default_locations(self) -> None:
        settings = self.service.get_settings()
        settings.update(
            {
                "dgi_pac_endpoint": "ftp://not-valid.example",
                "dgi_location_code": "123",
                "dgi_billing_point": "000",
            }
        )
        readiness = fiscal_readiness(settings)
        self.assertFalse(readiness["ready"])
        self.assertIn("pac_endpoint", readiness["missing"])
        self.assertIn("dgi_location_code", readiness["missing"])
        self.assertIn("billing_point", readiness["missing"])
        settings["dgi_pac_endpoint"] = "http://["
        self.assertIn("pac_endpoint", fiscal_readiness(settings)["missing"])

    def test_csv_itbms_alias_and_invalid_code(self) -> None:
        imported = self.service.import_products_csv(
            "sku,nombre,precio,itbms\nA1,Exento,10.00,0%\nA2,General,10.00,7%\nA3,Sin revisar,10.00,\n"
        )
        self.assertEqual(imported["inserted"], 3)
        by_sku = {product["sku"]: product for product in self.service.list_products()}
        self.assertEqual(by_sku["A1"]["tax_code"], "00")
        self.assertFalse(by_sku["A1"]["tax_assumed"])
        self.assertEqual(by_sku["A2"]["tax_code"], "01")
        self.assertEqual(by_sku["A3"]["tax_code"], "01")
        self.assertTrue(by_sku["A3"]["tax_assumed"])
        with self.assertRaises(ImportValidationError) as caught:
            self.service.import_products_csv("sku,nombre,precio,itbms\nA3,Mal,10.00,99\n")
        self.assertIn("ITBMS", caught.exception.details[0]["message"])
        self.assertEqual(len(self.service.list_products()), 3)
        # Supplying the tax code on a later import marks the row as reviewed.
        self.service.import_products_csv("sku,nombre,precio,itbms\nA3,Revisado,10.00,00\n")
        self.assertFalse(self.service.list_products(query="A3")[0]["tax_assumed"])


class LegacyMigrationTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = PROJECT_ROOT / ".test-work" / uuid.uuid4().hex
        self.workdir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)

    def test_v1_database_is_migrated_without_losing_sales(self) -> None:
        path = self.workdir / "legacy.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            PRAGMA user_version = 1;
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO settings(key,value) VALUES ('store_name','Tienda anterior');
            CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY AUTOINCREMENT, sku TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
                category_id INTEGER, price_cents INTEGER NOT NULL, cost_cents INTEGER NOT NULL DEFAULT 0,
                stock INTEGER NOT NULL DEFAULT 0, min_stock INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE sales (
                id INTEGER PRIMARY KEY AUTOINCREMENT, folio TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
                subtotal_cents INTEGER NOT NULL, discount_cents INTEGER NOT NULL DEFAULT 0,
                total_cents INTEGER NOT NULL, paid_cents INTEGER NOT NULL, change_cents INTEGER NOT NULL DEFAULT 0,
                payment_method TEXT NOT NULL CHECK (payment_method IN ('cash','card','transfer')),
                status TEXT NOT NULL DEFAULT 'completed', voided_at TEXT, void_reason TEXT
            );
            CREATE TABLE sale_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT, sale_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
                sku TEXT NOT NULL, name TEXT NOT NULL, unit_price_cents INTEGER NOT NULL,
                unit_cost_cents INTEGER NOT NULL, quantity INTEGER NOT NULL, line_total_cents INTEGER NOT NULL
            );
            CREATE TABLE inventory_movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL, delta INTEGER NOT NULL,
                reason TEXT NOT NULL, reference_type TEXT, reference_id INTEGER,
                note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            INSERT INTO products(sku,name,price_cents,cost_cents,stock,min_stock,active,created_at,updated_at)
                VALUES ('OLD-1','Producto antiguo',107,60,9,2,1,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z');
            INSERT INTO sales(folio,created_at,subtotal_cents,discount_cents,total_cents,paid_cents,change_cents,payment_method,status)
                VALUES ('V-000001','2026-01-01T12:00:00Z',107,0,107,107,0,'transfer','completed');
            INSERT INTO sale_items(sale_id,product_id,sku,name,unit_price_cents,unit_cost_cents,quantity,line_total_cents)
                VALUES (1,1,'OLD-1','Producto antiguo',107,60,1,107);
            """
        )
        conn.close()
        db = Database(path)
        service = POSService(db)
        self.assertEqual(service.get_settings()["store_name"], "Tienda anterior")
        self.assertEqual(service.get_settings()["country_code"], "PA")
        migrated_product = service.get_product(1)
        self.assertEqual(migrated_product["tax_code"], "01")
        self.assertTrue(migrated_product["tax_assumed"])
        old_sale = service.get_sale(1)
        self.assertEqual(old_sale["payment_method"], "transfer")
        self.assertEqual(old_sale["payment_reference"], "")
        self.assertEqual(old_sale["items"][0]["tax_code"], "01")
        self.assertTrue(old_sale["items"][0]["tax_assumed"])
        with self.assertRaises(ConflictError) as caught:
            service.fiscal_draft(1)
        self.assertEqual(caught.exception.code, "tax_classification_review_required")
        with db.read() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(sales)")}
        self.assertTrue({"payment_rail", "payment_reference"}.issubset(columns))
        # A migrated database accepts the new rails immediately.
        sale = service.create_sale(
            {
                "items": [{"product_id": 1, "quantity": 1}],
                "payment_method": "yappy",
                "payment_reference": "YAPPY-OLD-01",
            }
        )
        self.assertEqual(sale["payment_method"], "yappy")
        with self.assertRaises(ConflictError) as caught:
            service.fiscal_draft(sale["id"])
        self.assertEqual(caught.exception.code, "tax_classification_review_required")
        reviewed = service.update_product(1, {"tax_code": "00"})
        self.assertFalse(reviewed["tax_assumed"])
        self.assertEqual(reviewed["tax_code"], "00")
        reviewed_sale = service.create_sale(
            {
                "items": [{"product_id": 1, "quantity": 1}],
                "payment_method": "yappy",
                "payment_reference": "YAPPY-OLD-02",
            }
        )
        draft = service.fiscal_draft(reviewed_sale["id"])
        self.assertEqual(draft["items"][0]["tax_code"], "00")
        self.assertEqual(draft["totals"]["itbms_cents"], 0)


class PanamaServerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = PROJECT_ROOT / ".test-work" / uuid.uuid4().hex
        self.workdir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.service = POSService(Database(self.workdir / "api.db"))
        self.server = make_server(self.service, PROJECT_ROOT / "web", "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def request(self, method: str, path: str, body: dict | None = None, headers=None):
        import http.client

        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        sent = {"Accept": "application/json"}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            sent["Content-Type"] = "application/json"
        if headers:
            sent.update(headers)
        try:
            connection.request(method, path, body=raw, headers=sent)
            response = connection.getresponse()
            data = response.read()
            return response, data
        finally:
            connection.close()

    def json_request(self, method: str, path: str, body: dict | None = None):
        response, raw = self.request(method, path, body)
        return response, json.loads(raw.decode("utf-8"))

    def test_panama_http_flow_and_fiscal_endpoints(self) -> None:
        for bad_settings in ({"dgi_environment": []}, {"taxpayer_type": {}}):
            response, payload = self.json_request("PUT", "/api/settings", bad_settings)
            self.assertEqual(response.status, 400)
            self.assertEqual(payload["error"]["code"], "validation_error")
        response, readiness = self.json_request("GET", "/api/fiscal/readiness")
        self.assertEqual(response.status, 200)
        self.assertFalse(readiness["ready"])
        response, product = self.json_request(
            "POST",
            "/api/products",
            {"sku": "PA-1", "name": "Arroz", "price_cents": 107, "stock": 5, "tax_code": "01"},
        )
        self.assertEqual(response.status, 201)
        self.assertEqual(product["tax_code"], "01")
        response, payload = self.json_request(
            "POST",
            "/api/sales",
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "clave",
                "payment_reference": "",
            },
        )
        self.assertEqual(response.status, 400)
        self.assertEqual(payload["error"]["code"], "payment_reference_required")
        response, sale = self.json_request(
            "POST",
            "/api/sales",
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "clave",
                "payment_reference": "CLAVE-AUTH-42",
            },
        )
        self.assertEqual(response.status, 201)
        self.assertEqual(sale["payment_method"], "clave")
        self.assertEqual(sale["payment_reference"], "CLAVE-AUTH-42")
        response, draft = self.json_request("GET", f"/api/sales/{sale['id']}/fiscal-draft")
        self.assertEqual(response.status, 200)
        self.assertFalse(draft["official_document"])
        self.assertEqual(draft["totals"]["total_cents"], 107)
        self.assertEqual(draft["totals"]["itbms_cents"], 7)
        self.assertEqual(draft["payment"]["method"], "clave")
        response, raw = self.request("DELETE", "/api/fiscal/readiness")
        self.assertEqual(response.status, 405)
        self.assertEqual(response.getheader("Allow"), "GET")
        self.assertEqual(json.loads(raw)["error"]["code"], "method_not_allowed")
        response, payload = self.json_request("PATCH", f"/api/sales/{sale['id']}/fiscal-draft")
        self.assertEqual(response.status, 405)
        self.assertEqual(response.getheader("Allow"), "GET")


if __name__ == "__main__":
    unittest.main()
