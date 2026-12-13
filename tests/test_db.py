# -*- coding: utf-8 -*-
"""تست‌های پایگاه داده: قیدها، روابط و مهاجرت (۹ تست)."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app, init_db  # noqa: E402


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="khatoon-db-")
        self.db_path = os.path.join(self.tmp, "t.db")
        create_app(db_path=self.db_path)  # ساخت اسکیما + منوی اولیه

    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _insert_order(self, conn, token="tok-abcdefgh", subtotal=1000, discount=0, total=1000, customer_id=None):
        return conn.execute(
            "INSERT INTO orders (order_no, token, customer_id, customer_name, skey, subtotal, discount, total, created_at)"
            " VALUES (1001, ?, ?, 'x', 'x', ?, ?, ?, '2024-12-11 10:00:00')",
            (token, customer_id, subtotal, discount, total),
        ).lastrowid

    def _insert_item(self, conn, order_id, unit_price=100, qty=2, line_total=200):
        return conn.execute(
            "INSERT INTO order_items (order_id, food_id, food_name, unit_price, qty, line_total)"
            " VALUES (?, NULL, 'غذا', ?, ?, ?)",
            (order_id, unit_price, qty, line_total),
        ).lastrowid

    # ۱ #
    def test_tables_exist(self):
        conn = self._conn()
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        conn.close()
        for t in ("app_meta", "foods", "customers", "orders", "order_items"):
            self.assertIn(t, names)

    # ۲ #
    def test_menu_seeded_once(self):
        create_app(db_path=self.db_path)  # راه‌اندازی دوباره
        conn = self._conn()
        init_db(conn)  # مهاجرت‌ها دوباره اجرا شوند
        count = conn.execute("SELECT COUNT(*) AS c FROM foods").fetchone()["c"]
        conn.close()
        self.assertEqual(count, 8)

    # ۳ #
    def test_check_discount_bound(self):
        conn = self._conn()
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_order(conn, subtotal=1000, discount=1001, total=-1)
        conn.close()

    # ۴ #
    def test_check_total_consistency(self):
        conn = self._conn()
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_order(conn, subtotal=1000, discount=100, total=950)
        conn.close()

    # ۵ #
    def test_check_qty_positive(self):
        conn = self._conn()
        oid = self._insert_order(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_item(conn, oid, qty=0)
        conn.close()

    # ۶ #
    def test_check_line_total(self):
        conn = self._conn()
        oid = self._insert_order(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_item(conn, oid, unit_price=100, qty=2, line_total=250)
        conn.close()

    # ۷ #
    def test_token_unique(self):
        conn = self._conn()
        self._insert_order(conn, token="tok-12345678")
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_order(conn, token="tok-12345678")
        conn.close()

    # ۸ #
    def test_order_items_cascade(self):
        conn = self._conn()
        oid = self._insert_order(conn)
        self._insert_item(conn, oid)
        self._insert_item(conn, oid)
        conn.commit()
        conn.execute("DELETE FROM orders WHERE id = ?", (oid,))
        conn.commit()
        left = conn.execute("SELECT COUNT(*) AS c FROM order_items").fetchone()["c"]
        conn.close()
        self.assertEqual(left, 0)

    # ۹ #
    def test_customer_delete_sets_null(self):
        conn = self._conn()
        cur = conn.execute(
            "INSERT INTO customers (name, phone, skey, created_at) VALUES ('مشتری', '', 'x', '2024-12-11 09:00:00')")
        cid = cur.lastrowid
        oid = self._insert_order(conn, customer_id=cid)
        conn.commit()
        conn.execute("DELETE FROM customers WHERE id = ?", (cid,))
        conn.commit()
        row = conn.execute("SELECT customer_id FROM orders WHERE id = ?", (oid,)).fetchone()
        conn.close()
        self.assertIsNone(row["customer_id"])

    # ۱۰ #
    def test_one_open_session_per_table(self):
        conn = self._conn()
        conn.execute("INSERT INTO table_sessions (table_no, opened_at) VALUES (4, '2024-12-11 10:00:00')")
        conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO table_sessions (table_no, opened_at) VALUES (4, '2024-12-11 11:00:00')")
        # پس از بستن، باز کردن دوباره مجاز است
        conn.execute("UPDATE table_sessions SET closed_at = '2024-12-11 12:00:00' WHERE table_no = 4")
        conn.commit()
        conn.execute("INSERT INTO table_sessions (table_no, opened_at) VALUES (4, '2024-12-11 13:00:00')")
        conn.commit()
        # ستون‌های تسویه و تخت در orders
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(orders)")}
        conn.close()
        self.assertIn("session_id", cols)
        self.assertIn("settled_at", cols)


if __name__ == "__main__":
    unittest.main()
