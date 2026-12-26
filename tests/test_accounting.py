import json
import os
import sqlite3
import tempfile
import unittest

from app import create_app
from accounting import FIRST_INVOICE_NO, calculate_invoice


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="khatoon-accounting-test-")
        self.db_path = os.path.join(self.tmp.name, "test.db")
        self.app = create_app(db_path=self.db_path)
        self.app.config.update(TESTING=True)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def db(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_all_six_pages_and_rtl_assets(self):
        for path in (
            "/accounting", "/accounting/dashboard", "/accounting/invoices",
            "/accounting/expenses", "/accounting/inventory",
            "/accounting/reports", "/accounting/theme",
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            html = response.get_data(as_text=True)
            self.assertIn('lang="fa" dir="rtl"', html)
            self.assertIn("accounting/app.js", html)
        theme = self.client.get("/accounting/theme").get_data(as_text=True)
        self.assertIn('<bdi dir="ltr">021-56410052</bdi>', theme)
        self.assertIn('<bdi dir="ltr">@khatoon.1390</bdi>', theme)
        self.assertIn("#6E1423", theme)

    def test_menu_seed_and_invoice_counter(self):
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM accounting_menu_items").fetchone()[0], 19)
            self.assertEqual(conn.execute("SELECT MAX(number) FROM accounting_invoices").fetchone()[0], FIRST_INVOICE_NO - 1)
            self.assertEqual(conn.execute("SELECT price_toman FROM accounting_menu_items WHERE id = 'chelow-vaziri'").fetchone()[0], 950000)

    def test_invoice_math_and_persistence(self):
        response = self.client.post("/accounting/invoices/new", data={
            "customer": "مشتری حضوری", "order_type": "میز", "payment_method": "کارت بانکی",
            "discountPercent": "10",
            "items_json": json.dumps([{"menuItemId": "chelow-vaziri", "qty": 2}]),
        })
        self.assertEqual(response.status_code, 302)
        with self.db() as conn:
            row = conn.execute("SELECT * FROM accounting_invoices WHERE number = ?", (FIRST_INVOICE_NO,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["subtotal"], 1900000)
            self.assertEqual(row["discount_amount"], 190000)
            self.assertEqual(row["tax"], 171000)
            self.assertEqual(row["total"], 1881000)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM accounting_invoice_items WHERE invoice_id = ?", (row["id"],)).fetchone()[0], 1)
        self.assertIn("۱٬۸۸۱٬۰۰۰", self.client.get("/accounting/invoices").get_data(as_text=True))

    def test_invoice_api_defaults_and_discount_clamp(self):
        response = self.client.post("/accounting/api/invoices", json={
            "items": [{"menuItemId": "tea", "qty": 1}], "discountPercent": 150,
        })
        self.assertEqual(response.status_code, 201)
        payload = response.get_json()
        self.assertEqual(payload["invoice"]["customer"], "مشتری حضوری")
        self.assertEqual(payload["invoice"]["discount_percent"], 100)
        self.assertEqual(payload["invoice"]["total"], 0)

    def test_empty_and_invalid_invoices_are_rejected(self):
        before = self.client.get("/accounting/api/state").get_json()["invoices"]
        response = self.client.post("/accounting/api/invoices", json={"items": []})
        self.assertEqual(response.status_code, 400)
        for qty in (0, 1000):
            response = self.client.post("/accounting/api/invoices", json={
                "items": [{"menuItemId": "tea", "qty": qty}],
            })
            self.assertEqual(response.status_code, 400)
        response = self.client.post("/accounting/api/invoices", json={
            "items": [{"menuItemId": "not-a-menu-item", "qty": 1}],
        })
        self.assertEqual(response.status_code, 400)
        after = self.client.get("/accounting/api/state").get_json()["invoices"]
        self.assertEqual(len(before), len(after))

    def test_reports_reject_invalid_month_without_server_error(self):
        response = self.client.get("/accounting/reports?month=۱۴۰۵/۱۳")
        self.assertEqual(response.status_code, 200)
        self.assertIn("ماه واردشده معتبر نیست", response.get_data(as_text=True))

    def test_seed_is_idempotent_and_prototype_form_fields_work(self):
        with self.db() as conn:
            before = conn.execute("SELECT COUNT(*) FROM accounting_invoices").fetchone()[0]
        create_app(db_path=self.db_path)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM accounting_invoices").fetchone()[0], before)
        response = self.client.post("/accounting/invoices", data={
            "invCustomer": "", "invPay": "نقد", "invItem": "tea", "invQty": "2",
            "invDiscount": "0",
        })
        self.assertEqual(response.status_code, 302)
        with self.db() as conn:
            row = conn.execute("SELECT * FROM accounting_invoices WHERE number = ?", (FIRST_INVOICE_NO,)).fetchone()
            self.assertEqual(row["customer"], "مشتری حضوری")
            self.assertEqual(row["total"], 440000)

    def test_invoice_calculation_rounding(self):
        result = calculate_invoice([{"unit_price": 10000, "qty": 1}], 10)
        self.assertEqual(result["subtotal"], 10000)
        self.assertEqual(result["tax"], 900)
        self.assertEqual(result["total"], 10000)
        result = calculate_invoice([{"unit_price": 999, "qty": 1}], 0)
        self.assertEqual(result["total"], 1000)

    def test_expense_persists_and_changes_live_report(self):
        before = self.client.get("/accounting/api/state").get_json()["reports"]
        response = self.client.post("/accounting/expenses/new", data={
            "title": "هزینهٔ آزمون زنده", "category": "مواد اولیه", "amount": "123000",
            "payment_method": "نقد", "note": "تست",
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn("هزینهٔ آزمون زنده", self.client.get("/accounting/expenses").get_data(as_text=True))
        after = self.client.get("/accounting/api/state").get_json()["reports"]
        self.assertEqual(after["expenses"], before["expenses"] + 123000)
        self.assertEqual(after["profit"], before["profit"] - 123000)

    def test_invoice_search_and_inventory_restock(self):
        html = self.client.get("/accounting/invoices?q=۱۰۴۸").get_data(as_text=True)
        self.assertIn("#۱۰۴۸", html)
        self.assertNotIn("#۱۰۴۷", html)
        with self.db() as conn:
            old = conn.execute("SELECT stock FROM accounting_inventory WHERE id = 1").fetchone()[0]
        response = self.client.post("/accounting/inventory/1/restock", data={"qty": "5"})
        self.assertEqual(response.status_code, 302)
        with self.db() as conn:
            new = conn.execute("SELECT stock FROM accounting_inventory WHERE id = 1").fetchone()[0]
        self.assertEqual(new, old + 5)

    def test_javascript_has_live_interactions(self):
        response = self.client.get("/static/accounting/app.js")
        try:
            script = response.get_data(as_text=True)
        finally:
            response.close()
        self.assertIn("Intl.NumberFormat('fa-IR')", script)
        self.assertIn("localStorage", script)
        self.assertIn("navigator.clipboard", script)
        self.assertIn("themeButton.addEventListener", script)


if __name__ == "__main__":
    unittest.main()
