# -*- coding: utf-8 -*-
"""آزمون‌های یکپارچه‌سازی صندوق/حسابداری و ماژول مدیریت."""
import os
import secrets
import sqlite3
import tempfile
import unittest

from app import create_app


def token():
    return secrets.token_urlsafe(18).replace("-", "a").replace("_", "b")[:24]


class ManagementIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="khatoon-management-test-")
        self.db_path = os.path.join(self.tmp.name, "test.db")
        self.app = create_app(db_path=self.db_path)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def db(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def create_order(self, **extra):
        payload = {
            "token": token(), "items": [{"food_id": 1, "qty": 2}, {"food_id": 2, "qty": 1}],
            "discount": 350000, "customer_name": "مشتری آزمون",
        }
        payload.update(extra)
        return self.client.post("/api/orders", json=payload)

    def create_user(self, username="cashier01", role="کاربر صندوق"):
        return self.client.post("/management/users/new", data={
            "full_name": "علی صندوق", "username": username, "password": "12345678",
            "role": role, "phone": "09121234567",
        })

    def create_staff(self, user_id=1):
        return self.client.post("/management/staff/new", data={
            "full_name": "مریم پرسنل", "phone": "09351112233", "position": "صندوق‌دار",
            "user_id": user_id, "base_salary": "5000000", "hire_date": "1405/10/01",
        })

    def test_pos_settlement_creates_one_linked_invoice_and_preserves_snapshot(self):
        response = self.create_order()
        self.assertEqual(response.status_code, 201)
        response = self.client.post("/orders/1001/settle", data={"payment_method": "کارت بانکی"})
        self.assertEqual(response.status_code, 302)
        with self.db() as conn:
            order = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
            invoice = conn.execute(
                "SELECT * FROM accounting_invoices WHERE source_order_id = ?", (order["id"],)
            ).fetchone()
            self.assertIsNotNone(invoice)
            self.assertEqual(invoice["source_order_no"], 1001)
            self.assertEqual(invoice["pos_total"], 2000000)
            self.assertEqual(invoice["discount_amount"], 350000)
            self.assertEqual(invoice["subtotal"], 2350000)
            self.assertEqual(invoice["tax"], 200000)
            self.assertEqual(invoice["total"], 2200000)
            self.assertGreaterEqual(invoice["discount_percent"], 0)
            self.assertLessEqual(invoice["discount_percent"], 100)
            items = conn.execute(
                "SELECT * FROM accounting_invoice_items WHERE invoice_id = ? ORDER BY id",
                (invoice["id"],),
            ).fetchall()
            self.assertEqual(items[0]["name"], "چلوکباب نگین‌دار")
            self.assertEqual(items[0]["unit_price"], 850000)
            before = conn.execute("SELECT COUNT(*) FROM accounting_invoices").fetchone()[0]
        # تکرار تسویه و لغو تسویه نباید فاکتور را تکرار یا سفارش را قابل ویرایش کند.
        self.client.post("/orders/1001/settle", data={})
        self.client.post("/orders/1001/unsettle", data={})
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM accounting_invoices").fetchone()[0], before)
            self.assertIsNotNone(conn.execute("SELECT settled_at FROM orders WHERE order_no = 1001").fetchone()[0])
        html = self.client.get("/accounting/invoices?q=1001").get_data(as_text=True)
        self.assertIn("صندوق", html)
        self.assertIn("مبلغ صندوق", html)

    def test_batch_settlement_does_not_duplicate_previous_invoices(self):
        self.client.post("/tables/5/open")
        with self.db() as conn:
            session_id = conn.execute("SELECT id FROM table_sessions WHERE table_no = 5").fetchone()[0]
        self.assertEqual(self.create_order(session_id=session_id).status_code, 201)
        self.assertEqual(self.create_order(session_id=session_id).status_code, 201)
        self.client.post("/orders/1001/settle", data={})
        with self.db() as conn:
            before = conn.execute("SELECT COUNT(*) FROM accounting_invoices WHERE source_type = 'pos_order'").fetchone()[0]
        response = self.client.post("/tables/5/settle", json={"session_id": session_id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["settled_count"], 1)
        with self.db() as conn:
            after = conn.execute("SELECT COUNT(*) FROM accounting_invoices WHERE source_type = 'pos_order'").fetchone()[0]
            self.assertEqual(after, before + 1)
            self.assertEqual(conn.execute("SELECT COUNT(DISTINCT source_order_id) FROM accounting_invoices WHERE source_type = 'pos_order'").fetchone()[0], after)
        response = self.client.post("/tables/5/settle", json={"session_id": session_id})
        self.assertEqual(response.get_json()["settled_count"], 0)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM accounting_invoices WHERE source_type = 'pos_order'").fetchone()[0], after)

    def test_sync_pos_route_imports_legacy_settlement_once(self):
        self.assertEqual(self.create_order().status_code, 201)
        with self.db() as conn:
            conn.execute(
                "UPDATE orders SET settled_at = ? WHERE order_no = 1001",
                ("2026-12-12 08:00:00",),
            )
            conn.commit()
        response = self.client.post("/accounting/sync-pos")
        self.assertEqual(response.status_code, 302)
        with self.db() as conn:
            order = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
            invoice = conn.execute(
                "SELECT * FROM accounting_invoices WHERE source_order_id = ?", (order["id"],)
            ).fetchone()
            self.assertIsNotNone(invoice)
            self.assertEqual(invoice["source_order_no"], 1001)
            self.assertEqual(invoice["settled_at"], order["settled_at"])
            before = conn.execute("SELECT COUNT(*) FROM accounting_invoices").fetchone()[0]
        self.client.post("/accounting/sync-pos")
        with self.db() as conn:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM accounting_invoices").fetchone()[0], before
            )

    def test_cashier_user_is_stored_with_order(self):
        self.create_user()
        response = self.create_order(cashier_user_id=1)
        self.assertEqual(response.status_code, 201)
        with self.db() as conn:
            order = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
            self.assertEqual(order["cashier_user_id"], 1)
            self.assertEqual(order["cashier_name"], "علی صندوق")
        html = self.client.get("/orders/1001/invoice").get_data(as_text=True)
        self.assertIn("کاربر صندوق", html)
        response = self.create_order(cashier_user_id=999)
        self.assertEqual(response.status_code, 400)

    def test_user_staff_and_attendance_are_persistent(self):
        self.assertEqual(self.create_user().status_code, 302)
        self.assertEqual(self.create_staff().status_code, 302)
        with self.db() as conn:
            user = conn.execute("SELECT * FROM management_users").fetchone()
            self.assertNotEqual(user["password_hash"], "12345678")
            self.assertTrue(user["password_hash"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM staff_members").fetchone()[0], 1)
        for status in ("حاضر", "غایب"):
            response = self.client.post("/management/attendance/save", data={
                "staff_id": 1, "date": "1405/10/05", "status": status,
                "check_in": "09:00", "check_out": "17:00", "note": "آزمون",
            })
            self.assertEqual(response.status_code, 302)
        with self.db() as conn:
            rows = conn.execute("SELECT * FROM attendance_records").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "غایب")
            self.assertEqual(rows[0]["check_in"], "")
        self.assertIn("مریم پرسنل", self.client.get("/management/attendance?date=1405/10/05").get_data(as_text=True))
        state = self.client.get("/management/api/state").get_json()
        self.assertNotIn("password_hash", state["users"][0])

    def test_salary_payment_creates_accounting_expense_only_once(self):
        self.create_user()
        self.create_staff()
        payload = {
            "staff_id": 1, "period_year": 1405, "period_month": 10,
            "amount": 5000000, "payment_method": "نقد", "note": "حقوق آزمون",
        }
        self.assertEqual(self.client.post("/management/payroll/pay", data=payload).status_code, 302)
        with self.db() as conn:
            payment = conn.execute("SELECT * FROM salary_payments").fetchone()
            expense = conn.execute("SELECT * FROM accounting_expenses WHERE id = ?",
                                   (payment["accounting_expense_id"],)).fetchone()
            self.assertEqual(expense["category"], "حقوق پرسنل")
            self.assertEqual(expense["amount"], 5000000)
            before_expenses = conn.execute("SELECT COUNT(*) FROM accounting_expenses").fetchone()[0]
        self.client.post("/management/payroll/pay", data=payload)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM salary_payments").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM accounting_expenses").fetchone()[0], before_expenses)
        self.assertIn("حقوق مریم پرسنل", self.client.get("/management/finance").get_data(as_text=True))

    def test_management_finance_expense_is_shared_with_accounting(self):
        response = self.client.post("/management/finance/expense", data={
            "title": "هزینهٔ مدیریت آزمون", "category": "متفرقه", "amount": "123000",
            "payment_method": "نقد", "note": "تست",
        })
        self.assertEqual(response.status_code, 302)
        with self.db() as conn:
            row = conn.execute("SELECT * FROM accounting_expenses WHERE title = ?",
                               ("هزینهٔ مدیریت آزمون",)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["amount"], 123000)
        self.assertIn("هزینهٔ مدیریت آزمون", self.client.get("/accounting/expenses").get_data(as_text=True))

    def test_all_management_pages_render(self):
        for path in ("/management", "/management/users", "/management/staff",
                     "/management/attendance", "/management/payroll", "/management/finance"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            self.assertIn('data-page="management"', response.get_data(as_text=True))
            self.assertIn('lang="fa" dir="rtl"', response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
