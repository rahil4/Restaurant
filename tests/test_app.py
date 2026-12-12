# -*- coding: utf-8 -*-
"""تست‌های کارکردی سامانهٔ خاتون (۲۰ تست)."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app  # noqa: E402


def _token():
    import secrets
    return secrets.token_urlsafe(18).replace("-", "a").replace("_", "b")[:24]


class FunctionalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="khatoon-fn-")
        self.db_path = os.path.join(self.tmp, "t.db")
        self.app = create_app(db_path=self.db_path)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    # -- کمکی‌ها ------------------------------------------------------- #
    def _create_order(self, items=None, **extra):
        payload = {
            "token": _token(),
            "items": items or [{"food_id": 1, "qty": 1}],
            "discount": 0,
            "customer_name": "",
            "customer_phone": "",
            "save_customer": False,
        }
        payload.update(extra)
        return self.client.post("/api/orders", json=payload)

    def _db(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    # ۱ #
    def test_home_page_loads(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        html = r.data.decode("utf-8")
        self.assertIn("ثبت سفارش", html)
        self.assertIn("رستوران سنتی خاتون", html)

    # ۲ #
    def test_home_shows_seeded_menu(self):
        html = self.client.get("/").data.decode("utf-8")
        for name in ("چلوکباب نگین‌دار", "خوراک بناب", "چلو وزیری", "خوراک جوجه کباب مخصوص"):
            self.assertIn(name, html)
        self.assertIn("۸۵۰٬۰۰۰", html)

    # ۳ #
    def test_create_order_and_numbering(self):
        r1 = self._create_order()
        self.assertEqual(r1.status_code, 201)
        d1 = r1.get_json()
        self.assertTrue(d1["ok"] and d1["created"])
        self.assertEqual(d1["order_no"], 1001)
        self.assertIn("/orders/1001/invoice", d1["invoice_url"])

        r2 = self._create_order(items=[{"food_id": 2, "qty": 3}])
        d2 = r2.get_json()
        self.assertEqual(d2["order_no"], 1002)

    # ۴ #
    def test_duplicate_token_idempotent(self):
        token = _token()
        r1 = self._create_order(token=token)
        self.assertTrue(r1.get_json()["created"])
        r2 = self._create_order(token=token)
        d2 = r2.get_json()
        self.assertTrue(d2["ok"])
        self.assertFalse(d2["created"])
        self.assertEqual(d2["order_no"], r1.get_json()["order_no"])
        conn = self._db()
        count = conn.execute("SELECT COUNT(*) AS c FROM orders").fetchone()["c"]
        conn.close()
        self.assertEqual(count, 1)

    # ۵ #
    def test_invoice_shows_details(self):
        r = self._create_order(
            items=[{"food_id": 1, "qty": 2}, {"food_id": 2, "qty": 1}],
            discount=350000,
            customer_name="علی محمدی",
        )
        self.assertEqual(r.status_code, 201)
        html = self.client.get("/orders/1001/invoice").data.decode("utf-8")
        self.assertIn("چلوکباب نگین‌دار", html)
        self.assertIn("خوراک بناب نگین‌دار", html)
        self.assertIn("علی محمدی", html)
        self.assertIn("۲٬۳۵۰٬۰۰۰", html)   # جمع کل
        self.assertIn("۳۵۰٬۰۰۰", html)      # تخفیف
        self.assertIn("۲٬۰۰۰٬۰۰۰", html)    # قابل پرداخت
        self.assertIn("رستوران سنتی خاتون", html)

    # ۶ #
    def test_invoice_unknown_404(self):
        r = self.client.get("/orders/9999/invoice")
        self.assertEqual(r.status_code, 404)

    # ۷ #
    def test_discount_over_subtotal_rejected(self):
        r = self._create_order(discount=850001)
        self.assertEqual(r.status_code, 400)
        self.assertIn("تخفیف", r.get_json()["error"])

    # ۸ #
    def test_qty_bounds_rejected(self):
        r = self._create_order(items=[{"food_id": 1, "qty": 0}])
        self.assertEqual(r.status_code, 400)
        r = self._create_order(items=[{"food_id": 1, "qty": 1000}])
        self.assertEqual(r.status_code, 400)
        # دو ردیف از یک غذا که جمعشان بیش از سقف شود
        r = self._create_order(items=[{"food_id": 1, "qty": 500}, {"food_id": 1, "qty": 500}])
        self.assertEqual(r.status_code, 400)

    # ۹ #
    def test_too_many_distinct_items_rejected(self):
        items = [{"food_id": i, "qty": 1} for i in range(1, 102)]
        r = self._create_order(items=items)
        self.assertEqual(r.status_code, 400)
        self.assertIn("۱۰۰", r.get_json()["error"])

    # ۱۰ #
    def test_inactive_food_rejected(self):
        r = self.client.post("/menu/1/toggle", data={"next": "/menu"})
        self.assertEqual(r.status_code, 302)
        r = self._create_order(items=[{"food_id": 1, "qty": 1}])
        self.assertEqual(r.status_code, 400)
        self.assertIn("فعال", r.get_json()["error"])

    # ۱۱ #
    def test_auto_link_customer_exact_name(self):
        self.client.post("/customers", data={"name": "علی محمدی", "phone": "09121234567"})
        conn = self._db()
        cid = conn.execute("SELECT id FROM customers").fetchone()["id"]
        conn.close()
        r = self._create_order(customer_name="علی محمدی")
        self.assertEqual(r.status_code, 201)
        conn = self._db()
        row = conn.execute("SELECT customer_id FROM orders WHERE order_no = 1001").fetchone()
        conn.close()
        self.assertEqual(row["customer_id"], cid)

    # ۱۲ #
    def test_no_autolink_on_duplicate_names(self):
        self.client.post("/customers", data={"name": "رضا احمدی", "phone": ""})
        self.client.post("/customers", data={"name": "رضا احمدی", "phone": ""})
        r = self._create_order(customer_name="رضا احمدی")
        self.assertEqual(r.status_code, 201)
        conn = self._db()
        row = conn.execute("SELECT customer_id FROM orders WHERE order_no = 1001").fetchone()
        conn.close()
        self.assertIsNone(row["customer_id"])

    # ۱۳ #
    def test_save_customer_creates(self):
        r = self._create_order(customer_name="مشتری نو", customer_phone="09120000000", save_customer=True)
        self.assertEqual(r.status_code, 201)
        conn = self._db()
        c = conn.execute("SELECT * FROM customers").fetchone()
        o = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
        conn.close()
        self.assertEqual(c["name"], "مشتری نو")
        self.assertEqual(o["customer_id"], c["id"])

    # ۱۴ #
    def test_customer_crud_forms(self):
        r = self.client.post("/customers", data={"name": "مریم کریمی", "phone": "09351112233"})
        self.assertEqual(r.status_code, 302)
        r = self.client.post("/customers/1/edit", data={"name": "مریم کریمی‌راد", "phone": "09351112244"})
        self.assertEqual(r.status_code, 302)
        conn = self._db()
        row = conn.execute("SELECT * FROM customers WHERE id = 1").fetchone()
        conn.close()
        self.assertEqual(row["name"], "مریم کریمی‌راد")
        self.assertEqual(row["phone"], "09351112244")
        r = self.client.post("/customers/1/delete", data={"next": "/customers"})
        self.assertEqual(r.status_code, 302)
        conn = self._db()
        count = conn.execute("SELECT COUNT(*) AS c FROM customers").fetchone()["c"]
        conn.close()
        self.assertEqual(count, 0)

    # ۱۵ #
    def test_api_customers_search(self):
        self.client.post("/customers", data={"name": "علی محمدی", "phone": "09121234567"})
        for q in ("علی", "علي", "محمدی", "علي محمدي"):
            r = self.client.get(f"/api/customers?q={q}")
            data = r.get_json()
            self.assertTrue(data["ok"], q)
            self.assertEqual(len(data["customers"]), 1, q)
            self.assertEqual(data["customers"][0]["name"], "علی محمدی", q)

    # ۱۶ #
    def test_orders_search_by_number_and_name(self):
        self._create_order(customer_name="علی محمدی")
        self._create_order(customer_name="حسین رضایی", items=[{"food_id": 3, "qty": 1}])

        html = self.client.get("/orders?q=1002").data.decode("utf-8")
        self.assertIn("۱۰۰۲", html)
        self.assertNotIn("۱۰۰۱", html)

        # جست‌وجوی نام بدون حساسیت به فاصله و نوع «ی/ک»
        for q in ("علي محمدي", "علی محمدی", "علی‌محمدی"):
            html = self.client.get(f"/orders?q={q}").data.decode("utf-8")
            self.assertIn("۱۰۰۱", html, q)
            self.assertNotIn("۱۰۰۲", html, q)

    # ۱۷ #
    def test_menu_add_edit_toggle(self):
        r = self.client.post("/menu", data={"name": "کباب کوبیده", "price": "۲۵۰٬۰۰۰", "category": "کباب"})
        self.assertEqual(r.status_code, 302)
        html = self.client.get("/").data.decode("utf-8")
        self.assertIn("کباب کوبیده", html)

        conn = self._db()
        fid = conn.execute("SELECT id FROM foods WHERE name = 'کباب کوبیده'").fetchone()["id"]
        conn.close()

        r = self.client.post(f"/menu/{fid}/edit", data={"name": "کباب کوبیده مخصوص", "price": "300000", "category": "کباب"})
        self.assertEqual(r.status_code, 302)
        conn = self._db()
        row = conn.execute("SELECT * FROM foods WHERE id = ?", (fid,)).fetchone()
        conn.close()
        self.assertEqual(row["name"], "کباب کوبیده مخصوص")
        self.assertEqual(row["price"], 300000)

        r = self.client.post(f"/menu/{fid}/toggle", data={"next": "/menu"})
        self.assertEqual(r.status_code, 302)
        html = self.client.get("/").data.decode("utf-8")
        self.assertNotIn("کباب کوبیده مخصوص", html)

    # ۱۸ #
    def test_report_today_and_invalid_date(self):
        self._create_order(items=[{"food_id": 1, "qty": 1}], discount=50000)
        html = self.client.get("/report").data.decode("utf-8")
        self.assertIn("گزارش فروش روزانه", html)
        self.assertIn("۸۰۰٬۰۰۰", html)   # جمع فروش (۸۵۰٬۰۰۰ − ۵۰٬۰۰۰)
        self.assertIn("۵۰٬۰۰۰", html)     # جمع تخفیف‌ها

        r = self.client.get("/report?date=1403/09/21")
        self.assertEqual(r.status_code, 200)

        html = self.client.get("/report?date=1403/12/31").data.decode("utf-8")
        self.assertIn("معتبر نیست", html)

    # ۱۹ #
    def test_backup_download(self):
        self._create_order()
        r = self.client.get("/backup")
        self.assertEqual(r.status_code, 200)
        self.assertIn("khatoon-backup-", r.headers.get("Content-Disposition", ""))
        self.assertTrue(r.data.startswith(b"SQLite format 3\x00"))

    # ۲۰ #
    def test_no_store_and_redirect_guard(self):
        r = self.client.get("/")
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")

        r = self.client.post("/customers",
                             data={"name": "کاربر امن", "phone": "", "next": "https://evil.example/phish"},
                             follow_redirects=False)
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("evil", r.headers.get("Location", ""))
        self.assertTrue(r.headers.get("Location", "").endswith("/customers"))


if __name__ == "__main__":
    unittest.main()
