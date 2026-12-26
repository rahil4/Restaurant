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
        html = self.client.get("/order").data.decode("utf-8")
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
        html = self.client.get("/order").data.decode("utf-8")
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
        html = self.client.get("/order").data.decode("utf-8")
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


    # -- ویرایش فاکتور -------------------------------------------------- #
    def test_edit_order_items_and_totals(self):
        self._create_order(items=[{"food_id": 1, "qty": 2}, {"food_id": 2, "qty": 1}], discount=50000)
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 1, "qty": 1}, {"food_id": 3, "qty": 2}],
            "discount": 100000,
            "customer_name": "ویرایش‌شده",
        })
        self.assertEqual(r.status_code, 200)
        self.assertIn("/orders/1001/invoice", r.get_json()["invoice_url"])

        conn = self._db()
        o = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
        lines = conn.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (o["id"],)
        ).fetchall()
        conn.close()
        # food1: 850000×1 + food3: 800000×2 = 2,450,000
        self.assertEqual(o["subtotal"], 2450000)
        self.assertEqual(o["discount"], 100000)
        self.assertEqual(o["total"], 2350000)
        self.assertEqual(o["customer_name"], "ویرایش‌شده")
        self.assertEqual(len(lines), 2)  # food2 حذف و food3 اضافه شد
        self.assertEqual(lines[0]["food_name"], "چلوکباب نگین‌دار")
        self.assertEqual(lines[0]["qty"], 1)

        html = self.client.get("/orders/1001/invoice").data.decode("utf-8")
        self.assertIn("ویرایش‌شده", html)
        self.assertIn("۲٬۳۵۰٬۰۰۰", html)

    def test_edit_keeps_original_unit_price(self):
        self._create_order(items=[{"food_id": 4, "qty": 1}])  # خوراک بناب ۶۰۰٬۰۰۰
        # تغییر قیمت منو پس از ثبت سفارش
        r = self.client.post("/menu/4/edit", data={"name": "خوراک بناب", "price": "700000", "category": "خوراک"})
        self.assertEqual(r.status_code, 302)
        # ویرایش تعداد — قیمت واحد خط باید همان ۶۰۰٬۰۰۰ بماند
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 4, "qty": 2}], "discount": 0, "customer_name": ""})
        self.assertEqual(r.status_code, 200)
        conn = self._db()
        o = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
        line = conn.execute("SELECT * FROM order_items WHERE order_id = ?", (o["id"],)).fetchone()
        conn.close()
        self.assertEqual(line["unit_price"], 600000)
        self.assertEqual(line["line_total"], 1200000)
        self.assertEqual(o["total"], 1200000)

    def test_edit_cannot_add_inactive_food(self):
        self._create_order(items=[{"food_id": 1, "qty": 1}])
        self.client.post("/menu/2/toggle", data={"next": "/menu"})  # غیرفعال‌کردن food2
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 1, "qty": 1}, {"food_id": 2, "qty": 1}],
            "discount": 0, "customer_name": ""})
        self.assertEqual(r.status_code, 400)
        self.assertIn("فعال", r.get_json()["error"])

    def test_edit_existing_inactive_line_allowed(self):
        self._create_order(items=[{"food_id": 1, "qty": 1}, {"food_id": 2, "qty": 1}])
        self.client.post("/menu/2/toggle", data={"next": "/menu"})
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 1, "qty": 1}, {"food_id": 2, "qty": 3}],
            "discount": 0, "customer_name": ""})
        self.assertEqual(r.status_code, 200)
        conn = self._db()
        o = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
        line = conn.execute(
            "SELECT * FROM order_items WHERE order_id = ? AND food_id = 2", (o["id"],)
        ).fetchone()
        conn.close()
        self.assertEqual(line["qty"], 3)
        self.assertEqual(line["unit_price"], 650000)  # قیمت اولیه حفظ شد

    def test_edit_validation_rules(self):
        self._create_order(items=[{"food_id": 1, "qty": 1}])
        # تخفیف بیشتر از جمع
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 1, "qty": 1}], "discount": 900000, "customer_name": ""})
        self.assertEqual(r.status_code, 400)
        # خالی‌کردن همهٔ اقلام
        r = self.client.post("/orders/1001/edit", json={"items": [], "discount": 0, "customer_name": ""})
        self.assertEqual(r.status_code, 400)
        self.assertIn("حداقل", r.get_json()["error"])
        # تعداد نامعتبر
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 1, "qty": 0}], "discount": 0, "customer_name": ""})
        self.assertEqual(r.status_code, 400)

    def test_edit_orphan_line_preserved_and_removable(self):
        self._create_order(items=[{"food_id": 1, "qty": 1}, {"food_id": 2, "qty": 1}])
        conn = self._db()
        o = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
        orphan = conn.execute(
            "SELECT * FROM order_items WHERE order_id = ? AND food_id = 1", (o["id"],)
        ).fetchone()
        conn.execute("UPDATE order_items SET food_id = NULL WHERE id = ?", (orphan["id"],))
        conn.commit()
        conn.close()

        # ویرایش بدون دست‌زدن به خط یتیم → باید حفظ شود
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 2, "qty": 2}], "discount": 0, "customer_name": ""})
        self.assertEqual(r.status_code, 200)
        conn = self._db()
        kept = conn.execute("SELECT * FROM order_items WHERE id = ?", (orphan["id"],)).fetchone()
        conn.close()
        self.assertIsNotNone(kept)
        self.assertIsNone(kept["food_id"])

        # حذف صریح خط یتیم
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 2, "qty": 2}], "remove_ids": [orphan["id"]],
            "discount": 0, "customer_name": ""})
        self.assertEqual(r.status_code, 200)
        conn = self._db()
        gone = conn.execute("SELECT * FROM order_items WHERE id = ?", (orphan["id"],)).fetchone()
        o = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
        conn.close()
        self.assertIsNone(gone)
        self.assertEqual(o["total"], 1300000)  # فقط ۶۵۰٬۰۰۰×۲

    def test_edit_unknown_order_404(self):
        r = self.client.post("/orders/9999/edit", json={"items": [{"food_id": 1, "qty": 1}]})
        self.assertEqual(r.status_code, 404)
        r = self.client.get("/orders/9999/edit")
        self.assertEqual(r.status_code, 404)

    # -- سالن و تخت‌ها --------------------------------------------------- #
    def test_pos_shows_24_tables(self):
        html = self.client.get("/pos").data.decode("utf-8")
        self.assertEqual(html.count("data-table-card"), 24)
        self.assertIn("وضعیت تخت‌ها", html)

    def test_home_has_three_module_entries(self):
        html = self.client.get("/").data.decode("utf-8")
        self.assertIn('class="module-card module-pos"', html)
        self.assertIn('class="module-card module-accounting"', html)
        self.assertIn('class="module-card module-management"', html)

    def test_open_table_records_time_and_starts_timer(self):
        r = self.client.post("/tables/3/open")
        self.assertEqual(r.status_code, 302)
        conn = self._db()
        s = conn.execute("SELECT * FROM table_sessions WHERE table_no = 3").fetchone()
        count = conn.execute("SELECT COUNT(*) AS c FROM table_sessions").fetchone()["c"]
        conn.close()
        self.assertIsNone(s["closed_at"])
        self.assertEqual(count, 1)
        # باز کردن دوباره → جلسهٔ جدید ساخته نشود
        self.client.post("/tables/3/open")
        conn = self._db()
        count = conn.execute("SELECT COUNT(*) AS c FROM table_sessions").fetchone()["c"]
        conn.close()
        self.assertEqual(count, 1)
        html = self.client.get("/tables/3").data.decode("utf-8")
        self.assertIn("سفارش جدید", html)
        self.assertIn("data-timer", html)

    def test_table_order_settle_and_new_order_cycle(self):
        self.client.post("/tables/5/open")
        conn = self._db()
        sid = conn.execute("SELECT id FROM table_sessions WHERE table_no = 5").fetchone()["id"]
        conn.close()
        # سفارش اول برای تخت
        r = self._create_order(items=[{"food_id": 1, "qty": 1}], session_id=sid)
        self.assertEqual(r.status_code, 201)
        self.assertIn("/tables/5", r.get_json()["table_url"])
        conn = self._db()
        o = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
        conn.close()
        self.assertEqual(o["session_id"], sid)
        self.assertIsNone(o["settled_at"])
        # تسویهٔ فاکتور اول
        r = self.client.post("/orders/1001/settle", data={"next": "/tables/5"})
        self.assertEqual(r.status_code, 302)
        conn = self._db()
        o = conn.execute("SELECT * FROM orders WHERE order_no = 1001").fetchone()
        conn.close()
        self.assertIsNotNone(o["settled_at"])
        # سفارش جدید دوباره روی همان تخت
        r = self._create_order(items=[{"food_id": 2, "qty": 1}], session_id=sid)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["order_no"], 1002)

    def test_order_requires_open_session(self):
        conn = self._db()
        cur = conn.execute(
            "INSERT INTO table_sessions (table_no, opened_at, closed_at)"
            " VALUES (7, '2024-12-11 10:00:00', '2024-12-11 11:00:00')")
        sid = cur.lastrowid
        conn.commit()
        conn.close()
        r = self._create_order(session_id=sid)
        self.assertEqual(r.status_code, 400)
        r = self._create_order(session_id=99999)
        self.assertEqual(r.status_code, 400)

    def test_close_table_requires_all_settled(self):
        self.client.post("/tables/2/open")
        conn = self._db()
        sid = conn.execute("SELECT id FROM table_sessions WHERE table_no = 2").fetchone()["id"]
        conn.close()
        self._create_order(session_id=sid)
        # تا تسویهٔ کامل، تخت بسته نمی‌شود
        r = self.client.post("/tables/2/close")
        self.assertEqual(r.status_code, 302)
        conn = self._db()
        s = conn.execute("SELECT * FROM table_sessions WHERE id = ?", (sid,)).fetchone()
        conn.close()
        self.assertIsNone(s["closed_at"])
        # تسویه → بستن تخت → آزاد شدن
        self.client.post("/orders/1001/settle", data={"next": "/tables/2"})
        self.client.post("/tables/2/close")
        conn = self._db()
        s = conn.execute("SELECT * FROM table_sessions WHERE id = ?", (sid,)).fetchone()
        conn.close()
        self.assertIsNotNone(s["closed_at"])
        html = self.client.get("/tables/2").data.decode("utf-8")
        self.assertIn("خالی", html)

    def test_close_empty_table(self):
        self.client.post("/tables/9/open")
        r = self.client.post("/tables/9/close")
        self.assertEqual(r.status_code, 302)
        conn = self._db()
        s = conn.execute("SELECT * FROM table_sessions WHERE table_no = 9").fetchone()
        conn.close()
        self.assertIsNotNone(s["closed_at"])

    def test_settled_order_not_editable(self):
        self._create_order()
        self.client.post("/orders/1001/settle", data={"next": "/"})
        r = self.client.post("/orders/1001/edit", json={
            "items": [{"food_id": 1, "qty": 2}], "discount": 0, "customer_name": ""})
        self.assertEqual(r.status_code, 400)
        self.assertIn("تسویه", r.get_json()["error"])
        r = self.client.get("/orders/1001/edit")
        self.assertEqual(r.status_code, 302)

    def test_table_page_totals(self):
        self.client.post("/tables/4/open")
        conn = self._db()
        sid = conn.execute("SELECT id FROM table_sessions WHERE table_no = 4").fetchone()["id"]
        conn.close()
        self._create_order(items=[{"food_id": 1, "qty": 1}], session_id=sid)   # ۸۵۰٬۰۰۰
        self._create_order(items=[{"food_id": 2, "qty": 1}], session_id=sid)   # ۶۵۰٬۰۰۰
        self.client.post("/orders/1001/settle", data={"next": "/tables/4"})
        html = self.client.get("/tables/4").data.decode("utf-8")
        self.assertIn("۱٬۵۰۰٬۰۰۰", html)  # جمع کل تخت
        self.assertIn("۸۵۰٬۰۰۰", html)     # تسویه‌شده
        self.assertIn("۶۵۰٬۰۰۰", html)     # تسویه‌نشده


    # -- فاکتور تجمیعی و تسویهٔ گروهی تخت ---------------------------------- #
    def test_table_consolidated_invoice_and_batch_settle(self):
        self.client.post("/tables/10/open")
        conn = self._db()
        sid = conn.execute("SELECT id FROM table_sessions WHERE table_no = 10").fetchone()["id"]
        conn.close()
        self._create_order(items=[{"food_id": 1, "qty": 1}], session_id=sid)  # ۸۵۰٬۰۰۰
        self._create_order(items=[{"food_id": 2, "qty": 2}], session_id=sid)  # ۱٬۳۰۰٬۰۰۰
        self._create_order(items=[{"food_id": 3, "qty": 1}], session_id=sid)  # ۸۰۰٬۰۰۰
        self.client.post("/orders/1001/settle", data={"next": "/tables/10"})
        conn = self._db()
        first_settled_at = conn.execute(
            "SELECT settled_at FROM orders WHERE order_no = 1001"
        ).fetchone()["settled_at"]
        conn.close()

        r = self.client.get(f"/tables/10/invoice?session_id={sid}")
        self.assertEqual(r.status_code, 200)
        html = r.data.decode("utf-8")
        for text in ("فاکتور تجمیعی", "۱۰۰۱", "۱۰۰۲", "۱۰۰۳",
                     "۲٬۹۵۰٬۰۰۰", "۲٬۱۰۰٬۰۰۰", "۸۵۰٬۰۰۰"):
            self.assertIn(text, html)

        # تسویهٔ گروهی، فقط دو سفارش باقی‌مانده را به‌روز می‌کند.
        r = self.client.post("/tables/10/settle", data={"session_id": sid})
        self.assertEqual(r.status_code, 302)
        conn = self._db()
        rows = conn.execute("SELECT * FROM orders ORDER BY order_no").fetchall()
        conn.close()
        self.assertTrue(all(row["settled_at"] for row in rows))
        self.assertEqual(rows[0]["settled_at"], first_settled_at)

        # تکرار درخواست امن و idempotent است و تسویهٔ قبلی تکرار نمی‌شود.
        r = self.client.post("/tables/10/settle", json={"session_id": sid})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["settled_count"], 0)
        self.assertEqual(r.get_json()["already_settled_count"], 3)

    def test_close_with_settle_shows_final_invoice_with_previous_settled_order(self):
        self.client.post("/tables/11/open")
        conn = self._db()
        sid = conn.execute("SELECT id FROM table_sessions WHERE table_no = 11").fetchone()["id"]
        conn.close()
        self._create_order(items=[{"food_id": 1, "qty": 1}], session_id=sid)
        self._create_order(items=[{"food_id": 2, "qty": 1}], session_id=sid)
        self.client.post("/orders/1001/settle", data={"next": "/tables/11"})

        # یک کلیک: تسویهٔ همه + بستن تخت + هدایت به فاکتور نهایی
        r = self.client.post("/tables/11/close", data={"session_id": sid, "settle": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/tables/11/invoice", r.headers["Location"])
        conn = self._db()
        session = conn.execute("SELECT * FROM table_sessions WHERE id = ?", (sid,)).fetchone()
        rows = conn.execute("SELECT * FROM orders ORDER BY order_no").fetchall()
        conn.close()
        self.assertIsNotNone(session["closed_at"])
        self.assertTrue(all(row["settled_at"] for row in rows))

        html = self.client.get(r.headers["Location"]).data.decode("utf-8")
        self.assertIn("فاکتور نهایی بستن تخت", html)
        self.assertIn("۱۰۰۱", html)  # سفارش تسویه‌شدهٔ قبلی نیز لحاظ شده است
        self.assertIn("۱۰۰۲", html)
        self.assertIn("۱٬۵۰۰٬۰۰۰", html)
        html = self.client.get("/tables/11").data.decode("utf-8")
        self.assertIn("فاکتور نهایی تخت", html)
        html = self.client.get("/pos").data.decode("utf-8")
        self.assertIn("فاکتور نهایی", html)
        self.assertIn("/tables/11/invoice?session_id=", html)

    def test_table_batch_settle_is_scoped_to_requested_session(self):
        self.client.post("/tables/12/open")
        self.client.post("/tables/13/open")
        conn = self._db()
        sid12 = conn.execute("SELECT id FROM table_sessions WHERE table_no = 12").fetchone()["id"]
        sid13 = conn.execute("SELECT id FROM table_sessions WHERE table_no = 13").fetchone()["id"]
        conn.close()
        self._create_order(session_id=sid12)
        self._create_order(session_id=sid13)

        r = self.client.post("/tables/12/settle", json={"session_id": sid12})
        self.assertEqual(r.status_code, 200)
        conn = self._db()
        settled12 = conn.execute("SELECT settled_at FROM orders WHERE session_id = ?", (sid12,)).fetchone()["settled_at"]
        settled13 = conn.execute("SELECT settled_at FROM orders WHERE session_id = ?", (sid13,)).fetchone()["settled_at"]
        conn.close()
        self.assertIsNotNone(settled12)
        self.assertIsNone(settled13)
        # شناسهٔ نشست نباید از یک تخت به تخت دیگر قابل استفاده باشد.
        self.assertEqual(self.client.get(f"/tables/12/invoice?session_id={sid13}").status_code, 404)


    def test_zero_total_unsettled_order_can_be_batch_settled(self):
        self.client.post("/tables/14/open")
        conn = self._db()
        sid = conn.execute("SELECT id FROM table_sessions WHERE table_no = 14").fetchone()["id"]
        conn.close()
        self._create_order(items=[{"food_id": 1, "qty": 1}], discount=850000, session_id=sid)
        html = self.client.get("/tables/14").data.decode("utf-8")
        self.assertIn("تسویهٔ همهٔ سفارش‌ها", html)
        r = self.client.post("/tables/14/settle", json={"session_id": sid})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["settled_count"], 1)
        conn = self._db()
        settled_at = conn.execute("SELECT settled_at FROM orders WHERE order_no = 1001").fetchone()["settled_at"]
        conn.close()
        self.assertIsNotNone(settled_at)


if __name__ == "__main__":
    unittest.main()
