from __future__ import annotations

import unittest
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from puntolibre.db import Database
from puntolibre.errors import ConflictError, CreditLimitError, InsufficientPaymentError, ValidationError
from puntolibre.service import POSService

PROJECT_ROOT = Path(__file__).resolve().parent.parent
class ServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = PROJECT_ROOT / ".test-work" / uuid.uuid4().hex
        self.workdir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.db_path = self.workdir / "puntolibre.db"
        self.db = Database(self.db_path)
        self.now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.service = POSService(self.db, clock=lambda: self.now)
        self.today = datetime.now().astimezone().date().isoformat()

    def product(self, sku="A-001", name="Producto de prueba", price=1000, cost=600, stock=10, minimum=2):
        return self.service.create_product(
            {
                "sku": sku,
                "name": name,
                "price_cents": price,
                "cost_cents": cost,
                "stock": stock,
                "min_stock": minimum,
            }
        )


class CustomerCreditTestCase(ServiceTestCase):
    def customer(self, **overrides) -> dict:
        payload = {
            "name": "Cliente de prueba",
            "phone": "6000-0000",
            "address": "Chitré",
            "credit_limit_cents": 3000,
            "notes": "",
        }
        payload.update(overrides)
        return self.service.create_customer(payload)

    # --------------------------------------------------------------- customer CRUD
    def test_customer_codes_limits_and_edit_guard_balance(self) -> None:
        first = self.customer()
        second = self.customer(code="PAN-0100", name="Segundo")
        self.assertEqual(first["code"], "C-0001")
        self.assertEqual(second["code"], "PAN-0100")
        self.assertEqual(first["balance_cents"], 0)
        self.assertEqual(first["available_credit_cents"], 3000)
        self.assertTrue(first["active"])

        updated = self.service.update_customer(
            first["id"],
            {"name": "Cliente editado", "credit_limit_cents": 5000, "active": False},
        )
        self.assertEqual(updated["name"], "Cliente editado")
        self.assertEqual(updated["available_credit_cents"], 5000)
        self.assertFalse(updated["active"])
        self.assertNotIn(first["id"], [row["id"] for row in self.service.list_customers()])
        self.assertIn(
            first["id"],
            [row["id"] for row in self.service.list_customers(include_inactive=True)],
        )
        with self.assertRaises(ValidationError):
            self.service.update_customer(first["id"], {"balance_cents": 0})
        with self.assertRaises(ConflictError):
            self.service.create_customer({"name": "Duplicado", "code": "PAN-0100"})

    def test_customer_search_matches_code_name_and_phone(self) -> None:
        self.customer(code="TC-7", name="Tienda Central", phone="7000-1234")
        self.customer(code="TC-8", name="Otro", phone="6000-0000")
        self.assertEqual(
            [row["code"] for row in self.service.list_customers(query="central")], ["TC-7"]
        )
        self.assertEqual(
            [row["code"] for row in self.service.list_customers(query="TC-8")], ["TC-8"]
        )
        self.assertEqual(
            [row["code"] for row in self.service.list_customers(query="7000")], ["TC-7"]
        )

    # ------------------------------------------------------------ credit sales
    def test_credit_sale_charges_balance_and_requires_available_limit(self) -> None:
        product = self.product(price=1000, stock=10)
        customer = self.customer(credit_limit_cents=1500)
        with self.assertRaises(ValidationError) as context:
            self.service.create_sale(
                {
                    "items": [{"product_id": product["id"], "quantity": 1}],
                    "payment_method": "credit",
                }
            )
        self.assertEqual(context.exception.code, "customer_required")

        with self.assertRaises(CreditLimitError) as context:
            self.service.create_sale(
                {
                    "items": [{"product_id": product["id"], "quantity": 2}],
                    "payment_method": "credit",
                    "customer_id": customer["id"],
                }
            )
        self.assertEqual(context.exception.code, "credit_limit_exceeded")
        self.assertEqual(self.service.get_customer(customer["id"])["balance_cents"], 0)
        self.assertEqual(self.service.get_product(product["id"])["stock"], 10)
        self.assertEqual(self.service.list_sales(), [])

        sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "credit",
                "customer_id": customer["id"],
            }
        )
        self.assertEqual(sale["payment_method"], "credit")
        self.assertEqual(sale["customer_name"], customer["name"])
        self.assertEqual(sale["paid_cents"], 0)
        self.assertEqual(sale["change_cents"], 0)
        self.assertEqual(sale["payments"], [
            {"method": "credit", "amount_cents": 1000, "tendered_cents": 1000, "reference": ""}
        ])
        account = self.service.get_customer_account(customer["id"])
        self.assertEqual(account["customer"]["balance_cents"], 1000)
        self.assertEqual(account["customer"]["available_credit_cents"], 500)
        self.assertEqual(
            [(row["kind"], row["amount_cents"], row["sale_id"]) for row in account["movements"]],
            [("charge", 1000, sale["id"])],
        )
        self.assertEqual(self.service.get_product(product["id"])["stock"], 9)

    def test_inactive_customer_cannot_buy_on_credit(self) -> None:
        product = self.product()
        customer = self.customer()
        self.service.update_customer(customer["id"], {"active": False})
        with self.assertRaises(ConflictError) as context:
            self.service.create_sale(
                {
                    "items": [{"product_id": product["id"], "quantity": 1}],
                    "payment_method": "credit",
                    "customer_id": customer["id"],
                }
            )
        self.assertEqual(context.exception.code, "customer_inactive")

    # -------------------------------------------------------------- credit payments
    def test_credit_payment_reduces_balance_and_audits_movement(self) -> None:
        product = self.product(price=1000, stock=20)
        customer = self.customer(credit_limit_cents=5000)
        sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 3}],
                "payment_method": "credit",
                "customer_id": customer["id"],
            }
        )
        self.assertEqual(self.service.get_customer(customer["id"])["balance_cents"], 3000)
        with self.assertRaises(ValidationError):
            self.service.record_credit_payment(customer["id"], {"amount_cents": 500, "method": "yappy"})
        # First reference is valid; the second use of the same reference is not.
        self.service.record_credit_payment(
            customer["id"], {"amount_cents": 1000, "method": "yappy", "reference": "YAB-DUP"}
        )
        with self.assertRaises(ConflictError) as context:
            self.service.record_credit_payment(
                customer["id"],
                {"amount_cents": 500, "method": "yappy", "reference": "YAB-DUP"},
            )
        self.assertEqual(context.exception.code, "duplicate_payment_reference")
        with self.assertRaises(ValidationError):
            self.service.record_credit_payment(customer["id"], {"amount_cents": 9999, "method": "cash"})

        result = self.service.record_credit_payment(
            customer["id"], {"amount_cents": 2000, "method": "cash", "note": "Abono quincenal"}
        )
        self.assertEqual(result["payment"]["amount_cents"], 2000)
        self.assertEqual(result["payment"]["method"], "cash")
        self.assertEqual(result["customer"]["balance_cents"], 0)
        account = self.service.get_customer_account(customer["id"])
        self.assertEqual(
            account["movements"][0]["kind"], "payment"
        )
        self.assertEqual(account["movements"][0]["amount_cents"], -2000)
        self.assertEqual(account["movements"][0]["balance_after_cents"], 0)
        self.assertEqual(account["movements"][-1]["sale_id"], sale["id"])
        with self.assertRaises(ValidationError):
            self.service.record_credit_payment(customer["id"], {"amount_cents": 100, "method": "cash"})

    # --------------------------------------------------------------- mixed tender
    def test_mixed_payments_split_ticket_and_apply_only_credit_to_account(self) -> None:
        product = self.product(price=1000, stock=10)
        customer = self.customer(credit_limit_cents=2000)
        sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payments": [
                    {"method": "cash", "amount_cents": 500, "tendered_cents": 1000},
                    {"method": "yappy", "amount_cents": 300, "reference": "YAB-MIX"},
                    {"method": "credit", "amount_cents": 200},
                ],
                "customer_id": customer["id"],
            }
        )
        self.assertEqual(sale["payment_method"], "mixed")
        self.assertEqual(sale["paid_cents"], 1300)
        self.assertEqual(sale["change_cents"], 500)
        self.assertEqual(
            [(row["method"], row["amount_cents"], row["reference"]) for row in sale["payments"]],
            [("cash", 500, ""), ("yappy", 300, "YAB-MIX"), ("credit", 200, "")],
        )
        self.assertEqual(self.service.get_customer(customer["id"])["balance_cents"], 200)
        report = self.service.summary()
        by_method = {row["method"]: row for row in report["by_payment"]}
        self.assertEqual(by_method["cash"]["total_cents"], 500)
        self.assertEqual(by_method["yappy"]["total_cents"], 300)
        self.assertEqual(by_method["yappy"]["tickets"], 1)
        self.assertEqual(by_method["credit"]["total_cents"], 200)
        self.assertEqual(report["revenue_cents"], 1000)
        self.assertEqual(report["tickets"], 1)

    def test_mixed_payment_validation_rejects_mismatch_duplicates_and_missing_reference(self) -> None:
        product = self.product(price=1000)
        customer = self.customer(credit_limit_cents=5000)
        base = {
            "items": [{"product_id": product["id"], "quantity": 1}],
            "customer_id": customer["id"],
        }
        with self.assertRaises(ValidationError) as context:
            self.service.create_sale(
                {
                    **base,
                    "payments": [
                        {"method": "cash", "amount_cents": 400},
                        {"method": "yappy", "amount_cents": 400, "reference": "Y-1"},
                    ],
                }
            )
        self.assertEqual(context.exception.code, "payment_total_mismatch")
        with self.assertRaises(ValidationError):
            self.service.create_sale(
                {
                    **base,
                    "payments": [
                        {"method": "cash", "amount_cents": 500},
                        {"method": "cash", "amount_cents": 500},
                    ],
                }
            )
        with self.assertRaises(ValidationError) as context:
            self.service.create_sale(
                {
                    **base,
                    "payments": [
                        {"method": "cash", "amount_cents": 500},
                        {"method": "yappy", "amount_cents": 500},
                    ],
                }
            )
        self.assertEqual(context.exception.code, "payment_reference_required")
        with self.assertRaises(InsufficientPaymentError):
            self.service.create_sale(
                {
                    **base,
                    "payments": [{"method": "cash", "amount_cents": 1000, "tendered_cents": 500}],
                }
            )
        self.assertEqual(self.service.list_sales(), [])
        self.assertEqual(self.service.get_customer(customer["id"])["balance_cents"], 0)

    def test_voiding_credit_and_mixed_sales_reverses_the_charge(self) -> None:
        product = self.product(price=1000, stock=10)
        customer = self.customer(credit_limit_cents=3000)
        credit_sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 2}],
                "payment_method": "credit",
                "customer_id": customer["id"],
            }
        )
        mixed_sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payments": [
                    {"method": "cash", "amount_cents": 600, "tendered_cents": 600},
                    {"method": "credit", "amount_cents": 400},
                ],
                "customer_id": customer["id"],
            }
        )
        self.assertEqual(self.service.get_customer(customer["id"])["balance_cents"], 2400)
        self.service.void_sale(credit_sale["id"], {"reason": "cliente devolvió todo"})
        self.assertEqual(self.service.get_customer(customer["id"])["balance_cents"], 400)
        self.service.void_sale(mixed_sale["id"], {"reason": "error de cobro"})
        self.assertEqual(self.service.get_customer(customer["id"])["balance_cents"], 0)
        self.assertEqual(self.service.get_product(product["id"])["stock"], 10)
        account = self.service.get_customer_account(customer["id"])
        reversals = [row for row in account["movements"] if row["kind"] == "charge_reversal"]
        self.assertEqual(sorted(row["amount_cents"] for row in reversals), [-2000, -400])

    def test_v3_sales_are_backfilled_into_payment_splits(self) -> None:
        product = self.product(price=1000, stock=10)
        cash_sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "cash",
                "paid_cents": 1500,
            }
        )
        yappy_sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "yappy",
                "payment_reference": "OLD-YAPPY-1",
            }
        )
        # Simulate the previous application version: sales exist, but the
        # normalized payment table and its rows do not.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DROP TABLE sale_payments")
            conn.execute("PRAGMA user_version = 3")
        migrated = Database(self.db_path)
        with migrated.read() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 5)
            rows = conn.execute(
                "SELECT sale_id, method, amount_cents, tendered_cents, reference "
                "FROM sale_payments ORDER BY sale_id"
            ).fetchall()
        self.assertEqual(
            [(row["sale_id"], row["method"], row["amount_cents"], row["tendered_cents"], row["reference"]) for row in rows],
            [
                (cash_sale["id"], "cash", 1000, 1500, ""),
                (yappy_sale["id"], "yappy", 1000, 1000, "OLD-YAPPY-1"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
