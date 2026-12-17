from __future__ import annotations

import shutil
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from puntolibre.db import Database
from puntolibre.errors import ConflictError, ValidationError
from puntolibre.service import POSService

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class CashShiftTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = PROJECT_ROOT / ".test-work" / uuid.uuid4().hex
        self.workdir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.db_path = self.workdir / "puntolibre.db"
        self.db = Database(self.db_path)
        self.now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.service = POSService(self.db, clock=lambda: self.now)

    def product(self, sku="C-001", price=1000, stock=30):
        return self.service.create_product(
            {
                "sku": sku,
                "name": "Producto de caja",
                "price_cents": price,
                "cost_cents": 500,
                "stock": stock,
                "min_stock": 2,
            }
        )

    def customer(self, limit=5000):
        return self.service.create_customer(
            {"name": "Cliente de caja", "credit_limit_cents": limit}
        )

    def test_shift_can_only_be_opened_once_and_manual_movements_need_open_shift(self) -> None:
        self.assertIsNone(self.service.get_current_shift())
        with self.assertRaises(ConflictError) as context:
            self.service.record_cash_movement(
                {"kind": "cash_in", "amount_cents": 1000, "note": "Fondo adicional"}
            )
        self.assertEqual(context.exception.code, "no_open_shift")
        with self.assertRaises(ConflictError):
            self.service.close_shift({"counted_cash_cents": 0})

        shift = self.service.open_shift(
            {"opening_cash_cents": 10000, "register_name": "Caja 1", "opening_note": "Fondo inicial"}
        )
        self.assertEqual(shift["status"], "open")
        self.assertEqual(shift["expected_cash_cents"], 10000)
        self.assertEqual(shift["cash_summary"]["opening_cash_cents"], 10000)
        self.assertEqual(shift["cash_movements"], [])
        with self.assertRaises(ConflictError) as context:
            self.service.open_shift({"opening_cash_cents": 5000})
        self.assertEqual(context.exception.code, "shift_already_open")

    def test_cash_sales_credit_payments_and_manual_movements_feed_expected_cash(self) -> None:
        product = self.product()
        customer = self.customer(limit=5000)
        self.service.open_shift({"opening_cash_cents": 10000})

        cash_sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 2}],
                "payment_method": "cash",
                "paid_cents": 5000,
            }
        )
        self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "yappy",
                "payment_reference": "Y-CASH-TEST-1",
            }
        )
        mixed_sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payments": [
                    {"method": "cash", "amount_cents": 300, "tendered_cents": 500},
                    {"method": "yappy", "amount_cents": 200, "reference": "Y-CASH-TEST-2"},
                    {"method": "credit", "amount_cents": 500},
                ],
                "customer_id": customer["id"],
            }
        )
        # Fully credited sale: increases the receivable but not the drawer.
        self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "credit",
                "customer_id": customer["id"],
            }
        )
        # Credit payments only add to the drawer when the customer pays in cash.
        self.service.record_credit_payment(
            customer["id"], {"amount_cents": 800, "method": "cash"}
        )
        self.service.record_credit_payment(
            customer["id"],
            {"amount_cents": 300, "method": "clave", "reference": "CLAVE-CASH-1"},
        )
        self.service.record_cash_movement(
            {"kind": "cash_in", "amount_cents": 500, "note": "Cambio adicional"}
        )
        self.service.record_cash_movement(
            {"kind": "cash_out", "amount_cents": 200, "note": "Compra de bolsas"}
        )

        current = self.service.get_current_shift()
        self.assertIsNotNone(current)
        self.assertEqual(current["expected_cash_cents"], 10000 + 2000 + 300 + 800 + 500 - 200)
        summary = current["cash_summary"]
        self.assertEqual(summary["sale_cash_cents"], 2300)
        self.assertEqual(summary["credit_payment_cash_cents"], 800)
        self.assertEqual(summary["cash_in_cents"], 500)
        self.assertEqual(summary["cash_out_cents"], -200)
        self.assertEqual(summary["tickets_with_cash"], 2)
        self.assertEqual(current["status"], "open")
        kinds = [movement["kind"] for movement in current["cash_movements"]]
        self.assertEqual(kinds.count("sale_cash"), 2)
        self.assertEqual(kinds.count("credit_payment_cash"), 1)
        self.assertEqual(kinds.count("cash_in"), 1)
        self.assertEqual(kinds.count("cash_out"), 1)
        self.assertEqual(len(kinds), 5)
        self.assertEqual(
            {row["id"] for row in self.service.list_sales()} >= {cash_sale["id"], mixed_sale["id"]},
            True,
        )

    def test_voiding_sales_reverses_only_the_cash_portion_in_the_current_shift(self) -> None:
        product = self.product()
        customer = self.customer(limit=5000)
        self.service.open_shift({"opening_cash_cents": 5000})
        cash_sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 2}],
                "payment_method": "cash",
                "paid_cents": 2500,
            }
        )
        mixed_sale = self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payments": [
                    {"method": "cash", "amount_cents": 300, "tendered_cents": 300},
                    {"method": "credit", "amount_cents": 700},
                ],
                "customer_id": customer["id"],
            }
        )
        self.assertEqual(self.service.get_current_shift()["expected_cash_cents"], 5000 + 2000 + 300)
        self.service.void_sale(cash_sale["id"], {"reason": "devolución completa"})
        self.assertEqual(self.service.get_current_shift()["expected_cash_cents"], 5000 + 300)
        self.service.void_sale(mixed_sale["id"], {"reason": "cobro equivocado"})
        current = self.service.get_current_shift()
        self.assertEqual(current["expected_cash_cents"], 5000)
        self.assertEqual(current["cash_summary"]["sale_void_cash_cents"], -(2000 + 300))
        self.assertEqual(self.service.get_customer(customer["id"])["balance_cents"], 0)
        self.assertEqual(self.service.get_product(product["id"])["stock"], 30)

    def test_closing_shift_records_difference_and_later_cash_is_not_retroactive(self) -> None:
        product = self.product()
        self.service.open_shift({"opening_cash_cents": 10000})
        self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "cash",
                "paid_cents": 1200,
            }
        )
        closed = self.service.close_shift(
            {"counted_cash_cents": 10800, "closing_note": "Arqueo de prueba"}
        )
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["expected_cash_cents"], 11000)
        self.assertEqual(closed["counted_cash_cents"], 10800)
        self.assertEqual(closed["difference_cents"], -200)
        self.assertIsNotNone(closed["closed_at"])
        self.assertIsNone(self.service.get_current_shift())
        with self.assertRaises(ConflictError) as context:
            self.service.close_shift({"counted_cash_cents": 0})
        self.assertEqual(context.exception.code, "no_open_shift")

        # Cash activity after the closure is not added retroactively to it.
        self.service.create_sale(
            {
                "items": [{"product_id": product["id"], "quantity": 1}],
                "payment_method": "cash",
                "paid_cents": 1000,
            }
        )
        with self.db.read() as conn:
            unassigned = conn.execute(
                "SELECT amount_cents FROM cash_movements WHERE shift_id IS NULL"
            ).fetchall()
        self.assertEqual([row["amount_cents"] for row in unassigned], [1000])
        self.assertEqual(self.service.get_shift(closed["id"])["expected_cash_cents"], 11000)

        next_shift = self.service.open_shift({"opening_cash_cents": 2000})
        self.assertEqual(next_shift["expected_cash_cents"], 2000)
        history = self.service.list_shifts()
        self.assertEqual([row["id"] for row in history], [next_shift["id"], closed["id"]])
        self.assertNotIn("cash_movements", history[0])

    def test_shift_input_validation(self) -> None:
        with self.assertRaises(ValidationError):
            self.service.open_shift({"opening_cash_cents": -1})
        with self.assertRaises(ValidationError):
            self.service.open_shift({"opening_cash_cents": 100, "unknown": 1})
        self.service.open_shift({"opening_cash_cents": 0})
        with self.assertRaises(ValidationError):
            self.service.close_shift({"counted_cash_cents": -5})
        with self.assertRaises(ValidationError):
            self.service.record_cash_movement({"kind": "deposit", "amount_cents": 100, "note": "abc"})
        with self.assertRaises(ValidationError):
            self.service.record_cash_movement({"kind": "cash_in", "amount_cents": 0, "note": "abc"})
        with self.assertRaises(ValidationError):
            self.service.record_cash_movement({"kind": "cash_in", "amount_cents": 100, "note": "x"})


if __name__ == "__main__":
    unittest.main()
