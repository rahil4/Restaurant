#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ماژول حسابداری و مدیریت رستوران سنتی خاتون.

این blueprint از همان SQLite و Flask پروژه استفاده می‌کند و داده‌های
حسابداری را در جداول جدا از سفارش‌های سنتی نگهداری می‌کند.
"""
from __future__ import annotations

import calendar
import csv
import io
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone, time as dt_time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import jdatetime
from flask import (Blueprint, Response, current_app, flash, g, jsonify,
                   redirect, render_template, request, url_for)

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None


bp = Blueprint("accounting", __name__, url_prefix="/accounting")
BASE_DIR = Path(__file__).resolve().parent
MENU_FILE = BASE_DIR / "menu-items.json"
TAX_RATE = Decimal("0.10")
ROUNDING_TO = 1000
MAX_MONEY = 10 ** 15
MAX_QTY = 999
FIRST_INVOICE_NO = 1049

PAGE_META = {
    "dashboard": ("داشبورد", "نمای کلی فروش و وضعیت مالی امروز رستوران"),
    "invoices": ("فاکتورها", "مدیریت و ثبت فاکتورهای فروش"),
    "expenses": ("هزینه‌ها", "ثبت و پیگیری مخارج رستوران"),
    "inventory": ("انبار و موجودی", "موجودی مواد اولیه و هشدار کمبود"),
    "reports": ("گزارش‌گیری", "گزارش‌های فروش و سودآوری"),
    "theme": ("ظاهر و تم", "تنظیمات هویت بصری نرم‌افزار حسابداری خاتون"),
}
ORDER_TYPES = ("سالن سنتی", "بیرون‌بر", "میز")
PAYMENT_METHODS = ("کارت بانکی", "نقد", "نسیه")
EXPENSE_CATEGORIES = (
    "مواد اولیه", "حقوق پرسنل", "قبوض و انرژی", "اجاره", "تبلیغات", "متفرقه",
)
EXPENSE_PAYMENT_METHODS = ("نقد", "کارت بانکی", "پرداخت آنلاین")
WEEKDAYS_FA = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"]
J_MONTHS_FA = [
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
]

_A2P = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_P2A = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def fa_num(value) -> str:
    return str(value).translate(_A2P)


def to_ascii_digits(value) -> str:
    if value is None:
        return ""
    return str(value).translate(_P2A)


def money(value) -> str:
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        return ""
    return (("-" if n < 0 else "") + f"{abs(n):,}".replace(",", "٬").translate(_A2P))


def decimal_fa(value, places=1) -> str:
    """نمایش اعشاری فارسی برای نمودارها (بدون اعشار اضافی)."""
    s = f"{float(value):.{places}f}".rstrip("0").rstrip(".")
    if "." in s:
        s = s.replace(".", "٫")
    return s.translate(_A2P)


def search_key(value) -> str:
    s = to_ascii_digits(value or "")
    s = s.replace("ي", "ی").replace("ك", "ک").replace("أ", "ا").replace("إ", "ا")
    s = s.replace("ة", "ه").replace("ى", "ی").replace("\u200c", "").replace("\u200d", "")
    return re.sub(r"\s+", "", s).casefold()


def get_tz():
    try:
        return ZoneInfo(os.environ.get("KHATOON_TZ", "Asia/Tehran")) if ZoneInfo else timezone(timedelta(hours=3, minutes=30))
    except Exception:
        return timezone(timedelta(hours=3, minutes=30))


def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def local_now():
    return datetime.now(get_tz())


def as_utc_str(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_ts(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def local_timestamp(day, hour=12, minute=0) -> str:
    return as_utc_str(datetime.combine(day, dt_time(hour, minute), tzinfo=get_tz()))


def day_bounds(day=None):
    day = day or local_now().date()
    start = datetime.combine(day, dt_time.min, tzinfo=get_tz())
    return as_utc_str(start), as_utc_str(start + timedelta(days=1))


def month_bounds(year, month):
    first = jdatetime.date(year, month, 1).togregorian()
    if month == 12:
        next_j = jdatetime.date(year + 1, 1, 1)
    else:
        next_j = jdatetime.date(year, month + 1, 1)
    start = datetime(first.year, first.month, first.day, tzinfo=get_tz())
    end_g = next_j.togregorian()
    end = datetime(end_g.year, end_g.month, end_g.day, tzinfo=get_tz())
    return as_utc_str(start), as_utc_str(end)


def jalali_month_length(year, month):
    if month == 12:
        next_month = jdatetime.date(year + 1, 1, 1)
    else:
        next_month = jdatetime.date(year, month + 1, 1)
    return (next_month.togregorian() - jdatetime.date(year, month, 1).togregorian()).days


def shift_month(day, offset):
    """جابجایی ماه شمسی و بازگشت تاریخ میلادی متناظر (برای seed)."""
    jd = jdatetime.date.fromgregorian(date=day)
    index = jd.year * 12 + jd.month - 1 + offset
    year, month0 = divmod(index, 12)
    month = month0 + 1
    last = jalali_month_length(year, month)
    return jdatetime.date(year, month, min(jd.day, last)).togregorian()


def jalali_month_day(day, offset, day_of_month):
    """روز مشخصی از ماه شمسیِ جابه‌جاشده، به تاریخ میلادی."""
    jd = jdatetime.date.fromgregorian(date=day)
    index = jd.year * 12 + jd.month - 1 + offset
    year, month0 = divmod(index, 12)
    month = month0 + 1
    last = jalali_month_length(year, month)
    return jdatetime.date(year, month, min(day_of_month, last)).togregorian()


def parse_int(value, label="مقدار", lo=1, hi=10 ** 9):
    s = to_ascii_digits(str(value if value is not None else "")).strip()
    s = re.sub(r"[٬,\s]", "", s)
    if not re.fullmatch(r"\d+", s):
        raise ValueError(f"{label} نامعتبر است.")
    n = int(s)
    if not lo <= n <= hi:
        raise ValueError(f"{label} باید بین {fa_num(lo)} تا {fa_num(hi)} باشد.")
    return n


def parse_money(value, label="مبلغ"):
    return parse_int(value, label, 0, MAX_MONEY)


def parse_percent(value):
    s = to_ascii_digits(str(value if value is not None else "0")).strip()
    s = re.sub(r"[٬,\s]", "", s).replace("٫", ".")
    try:
        number = Decimal(s or "0")
        if not number.is_finite():
            raise InvalidOperation
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("درصد تخفیف نامعتبر است.")
    # تخفیف خارج از بازه، مانند پروتوتایپ، به نزدیک‌ترین مرز clamp می‌شود.
    number = max(Decimal(0), min(Decimal(100), number))
    return number


def numeric_percent(value: Decimal):
    return int(value) if value == value.to_integral_value() else float(value)


def percent_label(value) -> str:
    d = Decimal(str(value))
    return decimal_fa(d, 2)


def calculate_invoice(lines, discount_percent=0, discount_amount=None):
    """محاسبهٔ دقیق فاکتور با Decimal و گرد کردن نصف‌به‌بالا مانند Math.round.

    حالت عادی مانند پروتوتایپ با درصد تخفیف کار می‌کند. هنگام importٔ
    سفارش صندوق، ``discount_amount`` مبلغ تخفیف قطعی صندوق را می‌گیرد تا
    اسنپ‌شات سفارش بدون تغییر از دست نرود؛ درصد معادل نیز برای ذخیره در
    فاکتور حسابداری محاسبه می‌شود.
    """
    subtotal = sum(int(line["unit_price"]) * int(line["qty"]) for line in lines)
    if discount_amount is None:
        discount = parse_percent(discount_percent)
        after_discount = Decimal(subtotal) * (Decimal(100) - discount) / Decimal(100)
        discount_amount = int((Decimal(subtotal) - after_discount).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP))
    else:
        try:
            discount_amount = int(discount_amount)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("مبلغ تخفیف نامعتبر است.")
        if discount_amount < 0 or discount_amount > subtotal:
            raise ValueError("تخفیف نمی‌تواند بیشتر از جمع اقلام باشد.")
        discount = (Decimal(discount_amount) * Decimal(100) / Decimal(subtotal)
                    if subtotal else Decimal(0))
        after_discount = Decimal(subtotal - discount_amount)
    tax_exact = after_discount * TAX_RATE
    total_exact = after_discount + tax_exact
    total = int((total_exact / Decimal(ROUNDING_TO)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP) * ROUNDING_TO)
    tax = int(tax_exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return {
        "subtotal": subtotal,
        "discount_percent": numeric_percent(discount),
        "discount_label": percent_label(discount),
        "discount_amount": discount_amount,
        "after_discount": subtotal - discount_amount,
        "tax": tax,
        "total": total,
    }


# --------------------------------------------------------------------------- #
#  پایگاه داده و Seed
# --------------------------------------------------------------------------- #
SCHEMA = """
CREATE TABLE IF NOT EXISTS accounting_meta (
    key TEXT PRIMARY KEY, value TEXT
);
CREATE TABLE IF NOT EXISTS accounting_menu_items (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price_toman INTEGER NOT NULL CHECK (price_toman >= 0 AND price_toman <= 1000000000),
    signature INTEGER NOT NULL DEFAULT 0 CHECK (signature IN (0, 1))
);
CREATE TABLE IF NOT EXISTS accounting_invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    number INTEGER NOT NULL UNIQUE,
    customer TEXT NOT NULL DEFAULT 'مشتری حضوری',
    order_type TEXT NOT NULL DEFAULT 'سالن سنتی',
    subtotal INTEGER NOT NULL CHECK (subtotal >= 0),
    discount_percent REAL NOT NULL DEFAULT 0 CHECK (discount_percent >= 0 AND discount_percent <= 100),
    discount_amount INTEGER NOT NULL DEFAULT 0,
    tax INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL CHECK (total >= 0),
    payment_method TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'manual',
    source_order_id INTEGER,
    source_order_no INTEGER,
    source_session_id INTEGER,
    pos_total INTEGER,
    settled_at TEXT
);
CREATE TABLE IF NOT EXISTS accounting_invoice_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES accounting_invoices(id) ON DELETE CASCADE,
    menu_item_id TEXT,
    name TEXT NOT NULL,
    unit_price INTEGER NOT NULL CHECK (unit_price >= 0 AND unit_price <= 1000000000),
    qty INTEGER NOT NULL CHECK (qty BETWEEN 1 AND 999),
    line_total INTEGER NOT NULL CHECK (line_total = unit_price * qty)
);
CREATE TABLE IF NOT EXISTS accounting_expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK (amount > 0),
    payment_method TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS accounting_inventory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    stock INTEGER NOT NULL CHECK (stock >= 0 AND stock <= 1000000000),
    unit TEXT NOT NULL,
    min_stock INTEGER NOT NULL CHECK (min_stock >= 0 AND min_stock <= 1000000000),
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_acc_invoice_number ON accounting_invoices(number);
CREATE INDEX IF NOT EXISTS idx_acc_invoice_created ON accounting_invoices(created_at);
CREATE INDEX IF NOT EXISTS idx_acc_invoice_items ON accounting_invoice_items(invoice_id);
CREATE INDEX IF NOT EXISTS idx_acc_expense_created ON accounting_expenses(created_at);
"""


def _migrate_accounting_schema(conn: sqlite3.Connection) -> None:
    """افزودن ارتباط صندوق به پایگاه‌های نسخهٔ قبلی، بدون حذف داده."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(accounting_invoices)")}
    additions = {
        "source_type": "TEXT NOT NULL DEFAULT 'manual'",
        "source_order_id": "INTEGER",
        "source_order_no": "INTEGER",
        "source_session_id": "INTEGER",
        "pos_total": "INTEGER",
        "settled_at": "TEXT",
    }
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE accounting_invoices ADD COLUMN {name} {definition}")
    conn.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_acc_invoice_source_order
        ON accounting_invoices(source_order_id) WHERE source_order_id IS NOT NULL"""
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_acc_invoice_source_session
        ON accounting_invoices(source_session_id) WHERE source_session_id IS NOT NULL"""
    )


def _meta(conn, key):
    row = conn.execute("SELECT value FROM accounting_meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _seed_invoice(conn, menu, number, lines_in, created_at, customer="مشتری حضوری",
                  order_type="سالن سنتی", payment="کارت بانکی", status="پرداخت‌شده",
                  discount=0):
    lines = []
    for menu_id, qty in lines_in:
        item = menu[menu_id]
        lines.append({
            "menu_item_id": menu_id, "name": item["name"],
            "unit_price": item["price_toman"], "qty": qty,
        })
    calc = calculate_invoice(lines, discount)
    cur = conn.execute(
        """INSERT INTO accounting_invoices
        (number, customer, order_type, subtotal, discount_percent, discount_amount,
         tax, total, payment_method, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (number, customer, order_type, calc["subtotal"], calc["discount_percent"],
         calc["discount_amount"], calc["tax"], calc["total"], payment, status, created_at),
    )
    invoice_id = cur.lastrowid
    for line in lines:
        conn.execute(
            """INSERT INTO accounting_invoice_items
            (invoice_id, menu_item_id, name, unit_price, qty, line_total)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (invoice_id, line["menu_item_id"], line["name"], line["unit_price"],
             line["qty"], line["unit_price"] * line["qty"]),
        )


def _seed_expense(conn, title, category, amount, created_at, payment="نقد", note=""):
    conn.execute(
        """INSERT INTO accounting_expenses
        (title, category, amount, payment_method, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?)""",
        (title, category, amount, payment, note, created_at),
    )


def init_accounting_db(conn: sqlite3.Connection) -> None:
    """ساخت جداول و Seed یک‌بار؛ با هر راه‌اندازی دوباره امن است."""
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.executescript(SCHEMA)
    _migrate_accounting_schema(conn)
    if not _meta(conn, "accounting_menu_seeded"):
        data = json.loads(MENU_FILE.read_text(encoding="utf-8"))
        for item in data["items"]:
            conn.execute(
                """INSERT OR IGNORE INTO accounting_menu_items
                (id, name, category, price_toman, signature) VALUES (?, ?, ?, ?, ?)""",
                (item["id"], item["name"], item["category"], item["priceToman"],
                 1 if item.get("signature") else 0),
            )
        conn.execute(
            "INSERT OR REPLACE INTO accounting_meta (key, value) VALUES ('accounting_menu_seeded', ?)",
            (utc_now_str(),),
        )

    if not _meta(conn, "accounting_seed_v1"):
        menu_rows = conn.execute("SELECT * FROM accounting_menu_items").fetchall()
        menu = {r[0]: {"name": r[1], "price_toman": r[3]} for r in menu_rows}
        today = local_now().date()

        # فاکتورهای نمونهٔ پروتوتایپ؛ جمع اقلام و مالیات از همان داده محاسبه می‌شود.
        latest = [
            (1048, [("chelow-vaziri", 2), ("doogh", 1)], 13, 40, "میز ۳", "سالن سنتی", "کارت بانکی", "پرداخت‌شده"),
            (1047, [("chelow-koobideh", 1), ("mast-moosir", 1)], 13, 5, "بیرون‌بر", "بیرون‌بر", "نقد", "پرداخت‌شده"),
            (1046, [("hookah", 1), ("tea", 1)], 12, 50, "سالن سنتی", "سالن سنتی", "نسیه", "نسیه"),
            (1045, [("chelow-negin-dar", 1), ("zeytoon", 1)], 12, 20, "میز ۷", "سالن سنتی", "کارت بانکی", "پرداخت‌شده"),
            (1044, [("chelow-joojeh", 1), ("energy-drink", 1)], 12, 2, "بیرون‌بر", "بیرون‌بر", "کارت بانکی", "پرداخت جزئی"),
        ]
        for number, lines, hour, minute, customer, order_type, payment, status in latest:
            _seed_invoice(conn, menu, number, lines, local_timestamp(today, hour, minute),
                          customer, order_type, payment, status)

        # یک فاکتور دیگر امروز برای اینکه پرفروش‌ترین اقلام و KPI زنده باشند.
        _seed_invoice(conn, menu, 1037, [
            ("chelow-vaziri", 4), ("chelow-joojeh", 2), ("hookah", 1),
            ("tea", 1), ("doogh", 1), ("zeytoon", 1),
        ], local_timestamp(today, 10, 0), payment="نقد")

        # فروش هفت روز گذشته برای نمودار هفته.
        weekly = [
            (1038, 6, "chelow-vaziri", 8),
            (1039, 5, "chelow-bonab", 10),
            (1040, 4, "chelow-vaziri", 9),
            (1041, 3, "chelow-vaziri", 10),
            (1042, 2, "chelow-vaziri", 11),
            (1043, 1, "chelow-vaziri", 15),
        ]
        for number, days_ago, menu_id, qty in weekly:
            day = today - timedelta(days=days_ago)
            _seed_invoice(conn, menu, number, [(menu_id, qty)], local_timestamp(day, 19, 0),
                          payment="کارت بانکی")

        # فروش پنج ماه گذشته برای نمودار ماهانه. ماه جاری از همان فاکتورهای
        # جدول پروتوتایپ ساخته می‌شود تا فاکتور تجمیعی، نمودار هفتگی را تحریف نکند.
        monthly_qty = [400, 450, 385, 510, 480]
        for i, offset in enumerate(range(5, 0, -1)):
            day = jalali_month_day(today, -offset, 2)
            _seed_invoice(conn, menu, 1001 + i, [("chelow-vaziri", monthly_qty[i])],
                          local_timestamp(day, 12, 0), payment="کارت بانکی")

        # هزینه‌های پنج ماه گذشته برای گزارش سودآوری؛ هزینه‌های ماه جاری هم
        # پنج ردیف نمونهٔ دقیق پروتوتایپ در ادامه هستند.
        monthly_expenses = [
            ("خرید عمدهٔ مواد اولیه", "مواد اولیه", 18_000_000, "کارت بانکی"),
            ("حقوق پرسنل", "حقوق پرسنل", 5_000_000, "نقد"),
            ("اجارهٔ سالن", "اجاره", 5_000_000, "کارت بانکی"),
            ("قبوض آب، برق و گاز", "قبوض و انرژی", 3_000_000, "پرداخت آنلاین"),
            ("هزینه‌های متفرقه", "متفرقه", 4_000_000, "نقد"),
        ]
        for offset in range(5, 0, -1):
            day = jalali_month_day(today, -offset, 1)
            for title, category, amount, payment in monthly_expenses:
                _seed_expense(conn, title, category, amount, local_timestamp(day, 9, 0), payment)

        # پنج هزینهٔ نمونهٔ دقیق پروتوتایپ، با تاریخ‌های نسبت به امروز.
        prototype_expenses = [
            ("خرید گوشت گوسفندی (۱۲ کیلو)", "مواد اولیه", 4_800_000, 0, 11, "نقد"),
            ("خرید برنج ایرانی (۲۰ کیلو)", "مواد اولیه", 1_500_000, 0, 12, "کارت بانکی"),
            ("قبض گاز و برق رستوران", "قبوض و انرژی", 680_000, 1, 10, "پرداخت آنلاین"),
            ("تبلیغات پیج اینستاگرام", "تبلیغات", 500_000, 2, 10, "کارت بانکی"),
            ("تعمیر یخچال سالن", "متفرقه", 950_000, 3, 10, "نقد"),
        ]
        for title, category, amount, days_ago, hour, payment in prototype_expenses:
            _seed_expense(conn, title, category, amount,
                          local_timestamp(today - timedelta(days=days_ago), hour, 0), payment)

        inventory = [
            ("گوشت گوسفندی", 4, "کیلو", 10),
            ("برنج ایرانی", 12, "کیلو", 20),
            ("مرغ مخصوص جوجه‌کباب", 18, "کیلو", 10),
            ("زغال مخصوص کباب", 6, "کیسه", 5),
            ("نوشابه بطری", 48, "عدد", 24),
            ("سری قلیان", 8, "عدد", 3),
        ]
        now = utc_now_str()
        for name, stock, unit, minimum in inventory:
            conn.execute(
                """INSERT INTO accounting_inventory
                (name, stock, unit, min_stock, updated_at) VALUES (?, ?, ?, ?, ?)""",
                (name, stock, unit, minimum, now),
            )
        conn.execute(
            "INSERT OR REPLACE INTO accounting_meta (key, value) VALUES ('accounting_seed_v1', ?)",
            (utc_now_str(),),
        )
    conn.commit()


# --------------------------------------------------------------------------- #
#  اتصال صندوق به حسابداری و عملیات مشترک مالی
# --------------------------------------------------------------------------- #
POS_PAYMENT_METHODS = ("نقد", "کارت بانکی")


def insert_expense_record(conn: sqlite3.Connection, title, category, amount,
                          payment_method, note="", created_at=None):
    """درج یک هزینه در همان تراکنش فراخواننده؛ بدون commit پنهان."""
    title = str(title or "").strip()
    category = str(category or "").strip()
    payment_method = str(payment_method or "").strip()
    if not title or len(title) > 120:
        raise ValueError("شرح هزینه را وارد کنید (حداکثر ۱۲۰ نویسه).")
    if category not in EXPENSE_CATEGORIES:
        raise ValueError("دستهٔ هزینه نامعتبر است.")
    try:
        amount = int(amount)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("مبلغ هزینه نامعتبر است.")
    if amount <= 0 or amount > MAX_MONEY:
        raise ValueError("مبلغ هزینه باید بیشتر از صفر و در محدودهٔ مجاز باشد.")
    if payment_method not in EXPENSE_PAYMENT_METHODS:
        raise ValueError("روش پرداخت هزینه نامعتبر است.")
    note = str(note or "").strip()[:500]
    cur = conn.execute(
        """INSERT INTO accounting_expenses
        (title, category, amount, payment_method, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?)""",
        (title, category, amount, payment_method, note, created_at or utc_now_str()),
    )
    return cur.lastrowid


def sync_pos_order(conn: sqlite3.Connection, order, settled_at: str,
                   payment_method: str = "نقد", items=None):
    """ساخت فاکتور یکتای صندوق برای یک سفارش، داخل تراکنش جاری.

    اقلام از ``order_items`` کپی می‌شوند تا نام و قیمت historical سفارش حفظ
    شود. ``pos_total`` مبلغ صندوق را جدا نگه می‌دارد و مالیات/گرد کردن
    حسابداری طبق همان قاعدهٔ فاکتور محاسبه می‌شود.
    """
    if payment_method not in POS_PAYMENT_METHODS:
        raise ValueError("روش پرداخت صندوق باید نقد یا کارت بانکی باشد.")
    existing = conn.execute(
        "SELECT id FROM accounting_invoices WHERE source_order_id = ?",
        (order["id"],),
    ).fetchone()
    if existing is not None:
        return existing[0]
    if items is None:
        items = conn.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order["id"],)
        ).fetchall()
    lines = []
    for item in items:
        menu = conn.execute(
            "SELECT id FROM accounting_menu_items WHERE name = ? LIMIT 1",
            (item["food_name"],),
        ).fetchone()
        lines.append({
            "menu_item_id": menu[0] if menu is not None else None,
            "name": item["food_name"],
            "unit_price": item["unit_price"],
            "qty": item["qty"],
        })
    if not lines:
        raise ValueError("سفارش بدون قلم قابل انتقال به حسابداری نیست.")
    calc = calculate_invoice(lines, discount_amount=order["discount"])
    if calc["subtotal"] != order["subtotal"] or calc["after_discount"] != order["total"]:
        raise ValueError("جمع سفارش با اقلام آن سازگار نیست.")
    number = conn.execute(
        "SELECT COALESCE(MAX(number), ?) AS m FROM accounting_invoices",
        (FIRST_INVOICE_NO - 1,),
    ).fetchone()[0] + 1
    customer = order["customer_name"] or "مشتری حضوری"
    order_type = "میز" if order["session_id"] else "سالن سنتی"
    cur = conn.execute(
        """INSERT INTO accounting_invoices
        (number, customer, order_type, subtotal, discount_percent, discount_amount,
         tax, total, payment_method, status, created_at, source_type,
         source_order_id, source_order_no, source_session_id, pos_total, settled_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pos_order', ?, ?, ?, ?, ?)""",
        (number, customer, order_type, calc["subtotal"], calc["discount_percent"],
         calc["discount_amount"], calc["tax"], calc["total"], payment_method,
         "پرداخت‌شده", settled_at, order["id"], order["order_no"],
         order["session_id"], order["total"], settled_at),
    )
    invoice_id = cur.lastrowid
    for line in lines:
        conn.execute(
            """INSERT INTO accounting_invoice_items
            (invoice_id, menu_item_id, name, unit_price, qty, line_total)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (invoice_id, line["menu_item_id"], line["name"], line["unit_price"],
             line["qty"], line["unit_price"] * line["qty"]),
        )
    return invoice_id


def settle_orders_with_accounting(conn: sqlite3.Connection, order_ids,
                                  settled_at: str, payment_method: str = "نقد"):
    """تسویه و انتقال چند سفارش در یک تراکنش؛ تکرار ایمن است."""
    ids = list(dict.fromkeys(int(value) for value in order_ids))
    if not ids:
        return 0
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT * FROM orders WHERE id IN ({placeholders}) AND settled_at IS NULL ORDER BY id",
        ids,
    ).fetchall()
    settled = 0
    for order in rows:
        cur = conn.execute(
            "UPDATE orders SET settled_at = ? WHERE id = ? AND settled_at IS NULL",
            (settled_at, order["id"]),
        )
        if cur.rowcount:
            sync_pos_order(conn, order, settled_at, payment_method)
            settled += 1
    return settled


def sync_settled_pos_orders(conn: sqlite3.Connection):
    """انتقال سفارش‌های تسویه‌شدهٔ قدیمی که هنوز فاکتور متناظر ندارند."""
    rows = conn.execute(
        """SELECT o.* FROM orders o WHERE o.settled_at IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM accounting_invoices a WHERE a.source_order_id = o.id)
        ORDER BY o.id"""
    ).fetchall()
    for order in rows:
        sync_pos_order(conn, order, order["settled_at"], "نقد")
    return len(rows)


# --------------------------------------------------------------------------- #
#  دسترسی داده و serialization
# --------------------------------------------------------------------------- #
def get_db():
    # همین کلید و تنظیمات app.py استفاده می‌شود؛ اتصال مشترک در request.
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DB_PATH"], timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        g.db = conn
    return g.db


def get_menu_items():
    rows = get_db().execute(
        "SELECT * FROM accounting_menu_items ORDER BY rowid"
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["priceToman"] = item["price_toman"]
        result.append(item)
    return result


def invoice_from_row(row, items_rows):
    inv = dict(row)
    items = []
    for row_item in items_rows:
        item = dict(row_item)
        # هر دو نام‌گذاری برای مصرف فرم و قرارداد JSON در دسترس هستند.
        item["menuItemId"] = item["menu_item_id"]
        item["unitPrice"] = item["unit_price"]
        items.append(item)
    inv["items"] = items
    inv["items_text"] = " + ".join(
        item["name"] + (f" ×{fa_num(item['qty'])}" if item["qty"] > 1 else "")
        for item in items
    )
    inv["orderType"] = inv["order_type"]
    inv["paymentMethod"] = inv["payment_method"]
    inv["createdAt"] = inv["created_at"]
    inv["discountPercent"] = inv["discount_percent"]
    inv["discount_label"] = percent_label(inv["discount_percent"])
    inv["sourceType"] = inv.get("source_type", "manual")
    inv["sourceOrderNo"] = inv.get("source_order_no")
    inv["posTotal"] = inv.get("pos_total")
    return inv


def get_invoices(q=""):
    db = get_db()
    rows = db.execute("SELECT * FROM accounting_invoices ORDER BY number DESC").fetchall()
    result = []
    needle = search_key(q)
    numeric = re.sub(r"[#٬,\s]", "", to_ascii_digits(q or ""))
    for row in rows:
        items = db.execute(
            "SELECT * FROM accounting_invoice_items WHERE invoice_id = ? ORDER BY id",
            (row["id"],),
        ).fetchall()
        inv = invoice_from_row(row, items)
        if needle:
            haystack = search_key(" ".join([
                str(inv["number"]), str(inv.get("source_order_no") or ""),
                inv["customer"], inv["order_type"], inv["payment_method"],
                inv["status"], inv["items_text"], inv.get("source_type", ""),
            ]))
            if numeric.isdigit():
                matched = (numeric in str(inv["number"]) or
                           numeric in str(inv.get("source_order_no") or ""))
            else:
                matched = needle in haystack
            if not matched:
                continue
        result.append(inv)
    return result


def get_expenses():
    rows = get_db().execute(
        "SELECT * FROM accounting_expenses ORDER BY created_at DESC, id DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def get_inventory():
    rows = get_db().execute("SELECT * FROM accounting_inventory ORDER BY id").fetchall()
    result = []
    for row in rows:
        item = dict(row)
        stock, minimum = item["stock"], item["min_stock"]
        if minimum and stock < minimum * 0.5:
            status, label, css = "low", "کمبود — سفارش دهید", "low"
        elif minimum and stock < minimum:
            status, label, css = "mid", "رو به اتمام", "mid"
        else:
            status, label, css = "ok", "مطلوب", "ok"
        item.update(status=status, status_label=label, status_css=css,
                    stock_percent=min(100, round(stock * 100 / minimum)) if minimum else 100)
        result.append(item)
    return result


def _sum(rows, key):
    return sum(int(r[key]) for r in rows)


def _pct(current, previous):
    if not previous:
        return 100 if current else 0
    return round((current - previous) * 100 / previous)


def dashboard_data():
    invoices = get_invoices()
    expenses = get_expenses()
    inventory = get_inventory()
    today_start, today_end = day_bounds()
    today_invoices = [i for i in invoices if today_start <= i["created_at"] < today_end]
    today_expenses = [e for e in expenses if today_start <= e["created_at"] < today_end]
    yesterday_start, yesterday_end = day_bounds(local_now().date() - timedelta(days=1))
    yesterday_invoices = [i for i in invoices if yesterday_start <= i["created_at"] < yesterday_end]
    yesterday_expenses = [e for e in expenses if yesterday_start <= e["created_at"] < yesterday_end]

    now_j = jdatetime.date.fromgregorian(date=local_now().date())
    month_start, month_end = month_bounds(now_j.year, now_j.month)
    prev_j = jdatetime.date(now_j.year - (now_j.month == 1), 12 if now_j.month == 1 else now_j.month - 1, 1)
    prev_start, prev_end = month_bounds(prev_j.year, prev_j.month)
    month_invoices = [i for i in invoices if month_start <= i["created_at"] < month_end]
    month_expenses = [e for e in expenses if month_start <= e["created_at"] < month_end]
    prev_invoices = [i for i in invoices if prev_start <= i["created_at"] < prev_end]
    prev_expenses = [e for e in expenses if prev_start <= e["created_at"] < prev_end]

    sales_today = _sum(today_invoices, "total")
    expenses_today = _sum(today_expenses, "amount")
    sales_month = _sum(month_invoices, "total")
    expenses_month = _sum(month_expenses, "amount")
    profit_month = sales_month - expenses_month
    prev_sales_month = _sum(prev_invoices, "total")
    prev_expenses_month = _sum(prev_expenses, "amount")
    prev_profit = prev_sales_month - prev_expenses_month

    # هفت روز گذشته، از قدیمی به امروز.
    weekly = []
    for days_ago in range(6, -1, -1):
        day = local_now().date() - timedelta(days=days_ago)
        start, end = day_bounds(day)
        total = _sum([i for i in invoices if start <= i["created_at"] < end], "total")
        jd = jdatetime.date.fromgregorian(date=day)
        label = "امروز" if days_ago == 0 else WEEKDAYS_FA[jd.weekday()]
        weekly.append({"label": label, "total": total, "value": decimal_fa(total / 1_000_000, 1)})
    max_week = max([w["total"] for w in weekly] or [1])
    for w in weekly:
        w["height"] = round(w["total"] * 100 / max_week) if max_week else 0
        w["title"] = f"{w['label']}: {money(w['total'])} تومان"
    best = max(weekly, key=lambda w: w["total"]) if weekly else {"label": "—"}
    best_label = best["label"] if weekly and best["total"] else "—"

    # ترکیب هزینه‌های ماه جاری به پنج گروه مشخص سند.
    groups = [
        {"key": "materials", "label": "مواد اولیه", "color": "var(--kht-emerald)", "amount": 0},
        {"key": "salary", "label": "حقوق پرسنل", "color": "var(--kht-turq)", "amount": 0},
        {"key": "utilities", "label": "قبوض و انرژی", "color": "var(--kht-gold)", "amount": 0},
        {"key": "rent", "label": "اجاره", "color": "var(--kht-wine)", "amount": 0},
        {"key": "other", "label": "سایر", "color": "var(--kht-gold-soft)", "amount": 0},
    ]
    for expense in month_expenses:
        category = expense["category"]
        key = ("materials" if category == "مواد اولیه" else
               "salary" if category == "حقوق پرسنل" else
               "utilities" if category == "قبوض و انرژی" else
               "rent" if category == "اجاره" else "other")
        next(g for g in groups if g["key"] == key)["amount"] += expense["amount"]
    total_cost = sum(g["amount"] for g in groups)
    cursor = 0
    segments = []
    for i, group in enumerate(groups):
        if i == len(groups) - 1:
            percent = max(0, 100 - cursor)
        else:
            percent = round(group["amount"] * 100 / total_cost) if total_cost else 0
            percent = min(percent, 100 - cursor)
        group["percent"] = percent
        if percent:
            segments.append(f"{group['color']} {cursor}% {cursor + percent}%")
            cursor += percent
    if not segments:
        segments = ["var(--kht-line) 0% 100%"]
    donut_gradient = "conic-gradient(" + ", ".join(segments) + ")"

    # پرفروش‌ترین اقلام امروز از خطوط واقعی فاکتورها.
    seller_map = {}
    for inv in today_invoices:
        for item in inv["items"]:
            seller_map[item["name"]] = seller_map.get(item["name"], 0) + item["qty"]
    sellers = [{"name": name, "qty": qty} for name, qty in seller_map.items()]
    sellers.sort(key=lambda x: (-x["qty"], x["name"]))
    sellers = sellers[:5]
    max_seller = sellers[0]["qty"] if sellers else 1
    for seller in sellers:
        seller["percent"] = round(seller["qty"] * 100 / max_seller)

    return {
        "sales_today": sales_today,
        "invoice_count_today": len(today_invoices),
        "expenses_today": expenses_today,
        "profit_month": profit_month,
        "receivables": _sum([i for i in invoices if i["status"] != "پرداخت‌شده"], "total"),
        "sales_delta": _pct(sales_today, _sum(yesterday_invoices, "total")),
        "invoice_count_delta": _pct(len(today_invoices), len(yesterday_invoices)),
        "expense_delta": _pct(expenses_today, _sum(yesterday_expenses, "amount")),
        "profit_delta": _pct(profit_month, prev_profit),
        "receivables_delta": _pct(_sum([i for i in invoices if i["status"] != "پرداخت‌شده"], "total"), 0),
        "weekly": weekly,
        "best_day": best_label,
        "cost_groups": groups,
        "cost_total": total_cost,
        "cost_total_label": decimal_fa(total_cost / 1_000_000, 1) + " م",
        "donut_gradient": donut_gradient,
        "latest_invoices": sorted(invoices, key=lambda i: (i["created_at"], i["number"]), reverse=True)[:5],
        "sellers": sellers,
        "inventory": inventory,
    }


def reports_data(year=None, month=None):
    now_j = jdatetime.date.fromgregorian(date=local_now().date())
    year = year or now_j.year
    month = month or now_j.month
    start, end = month_bounds(year, month)
    all_invoices = get_invoices()
    all_expenses = get_expenses()
    invoices = [i for i in all_invoices if start <= i["created_at"] < end]
    expenses = [e for e in all_expenses if start <= e["created_at"] < end]
    sales = _sum(invoices, "total")
    expense_total = _sum(expenses, "amount")
    profit = sales - expense_total
    count = len(invoices)
    average = round(sales / count) if count else 0
    margin = round(profit * 100 / sales) if sales else 0

    months = []
    for offset in range(5, -1, -1):
        index = year * 12 + month - 1 - offset
        y, m0 = divmod(index, 12)
        m = m0 + 1
        ms, me = month_bounds(y, m)
        total = _sum([i for i in all_invoices if ms <= i["created_at"] < me], "total")
        months.append({"year": y, "month": m, "label": J_MONTHS_FA[m - 1], "total": total,
                       "value": decimal_fa(total / 1_000_000, 1)})
    max_month = max([m["total"] for m in months] or [1])
    for m in months:
        m["height"] = round(m["total"] * 100 / max_month) if max_month else 0
        m["title"] = f"{m['label']}: {money(m['total'])} تومان"
    return {
        "year": year, "month": month, "month_label": f"{J_MONTHS_FA[month - 1]} {fa_num(year)}",
        "sales": sales, "expenses": expense_total, "profit": profit,
        "invoice_count": count, "average": average, "margin": margin,
        "months": months,
    }


def render_page(template, page, **context):
    context.setdefault("q", request.args.get("q", ""))
    return render_template(
        f"accounting/{template}.html", page=page, page_meta=PAGE_META[page],
        today_label=current_today_label(), menu_items=get_menu_items(), **context,
    )


def current_today_label():
    jd = jdatetime.date.fromgregorian(date=local_now().date())
    return f"{WEEKDAYS_FA[jd.weekday()]} {fa_num(jd.day)} {J_MONTHS_FA[jd.month - 1]} {fa_num(jd.year)}"


# --------------------------------------------------------------------------- #
#  صفحات
# --------------------------------------------------------------------------- #
@bp.route("")
@bp.route("/")
@bp.route("/dashboard")
def dashboard():
    return render_page("dashboard", "dashboard", data=dashboard_data())


@bp.route("/invoices")
def invoices():
    q = request.args.get("q", "").strip()
    return render_page("invoices", "invoices", rows=get_invoices(q), q=q)


@bp.route("/expenses")
def expenses():
    return render_page("expenses", "expenses", rows=get_expenses())


@bp.route("/inventory")
def inventory():
    return render_page("inventory", "inventory", rows=get_inventory())


def parse_report_month(raw):
    if not raw:
        return None, None
    parts = to_ascii_digits(raw).replace("-", "/").split("/")
    if len(parts) != 2:
        raise ValueError("ماه واردشده معتبر نیست. نمونه: ۱۴۰۵/۱۰")
    try:
        year, month = int(parts[0]), int(parts[1])
    except (TypeError, ValueError):
        raise ValueError("ماه واردشده معتبر نیست. نمونه: ۱۴۰۵/۱۰")
    if not 1 <= month <= 12 or not 1178 <= year <= 1500:
        raise ValueError("ماه واردشده معتبر نیست. نمونه: ۱۴۰۵/۱۰")
    return year, month


@bp.route("/reports")
def reports():
    raw = request.args.get("month", "").strip()
    error = None
    try:
        year, month = parse_report_month(raw)
    except ValueError as exc:
        error = str(exc)
        year = month = None
    return render_page("reports", "reports", data=reports_data(year, month), error=error)


@bp.route("/theme")
def theme():
    return render_page("theme", "theme")


# --------------------------------------------------------------------------- #
#  ثبت فاکتور و هزینه (فرم + JSON)
# --------------------------------------------------------------------------- #
def _request_data():
    if request.is_json:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}
    return request.form


def _wants_json():
    return request.is_json or request.path.startswith("/accounting/api/") or request.headers.get("X-Requested-With") == "fetch"


def _create_invoice():
    db = get_db()
    data = _request_data()
    try:
        if request.is_json:
            raw_lines = data.get("items") or []
        elif data.get("items_json"):
            try:
                raw_lines = json.loads(data.get("items_json"))
            except (TypeError, ValueError):
                raise ValueError("اقلام فاکتور نامعتبر است.")
        elif data.get("invItem") or data.get("menuItemId") or data.get("menu_item_id"):
            # فرم سادهٔ مبتنی بر idهای پروتوتایپ نیز پشتیبانی می‌شود.
            raw_lines = [{
                "menuItemId": data.get("invItem") or data.get("menuItemId") or data.get("menu_item_id"),
                "qty": data.get("invQty") or data.get("qty") or 1,
            }]
        else:
            raw_lines = []
        if not isinstance(raw_lines, list) or not raw_lines:
            raise ValueError("ابتدا حداقل یک قلم به فاکتور اضافه کنید")
        if len(raw_lines) > 100:
            raise ValueError("فاکتور نمی‌تواند بیش از ۱۰۰ قلم داشته باشد.")

        customer = str(data.get("customer") or data.get("invCustomer") or "").strip() or "مشتری حضوری"
        if len(customer) > 80:
            raise ValueError("نام مشتری حداکثر ۸۰ نویسه است.")
        raw_order_type = data.get("order_type") or data.get("orderType")
        if raw_order_type:
            order_type = str(raw_order_type).strip()
        elif customer.startswith("میز"):
            order_type = "میز"
        elif customer.startswith("بیرون‌بر"):
            order_type = "بیرون‌بر"
        else:
            order_type = "سالن سنتی"
        if order_type not in ORDER_TYPES:
            raise ValueError("نوع سفارش نامعتبر است.")
        payment = str(data.get("payment_method") or data.get("paymentMethod") or data.get("invPay") or "کارت بانکی").strip()
        if payment not in PAYMENT_METHODS:
            raise ValueError("روش پرداخت نامعتبر است.")
        discount = data.get("discountPercent", data.get("discount_percent", data.get("invDiscount", 0)))

        db.execute("BEGIN IMMEDIATE")
        try:
            lines = []
            for raw in raw_lines:
                if not isinstance(raw, dict):
                    raise ValueError("اقلام فاکتور نامعتبر است.")
                menu_id = raw.get("menuItemId") or raw.get("menu_item_id") or raw.get("id")
                if menu_id is not None:
                    item = db.execute("SELECT * FROM accounting_menu_items WHERE id = ?", (menu_id,)).fetchone()
                elif raw.get("name"):
                    item = db.execute("SELECT * FROM accounting_menu_items WHERE name = ?", (raw["name"],)).fetchone()
                else:
                    item = None
                if item is None:
                    raise ValueError("یکی از اقلام منو یافت نشد.")
                if not 0 <= item["price_toman"] <= 10 ** 9:
                    raise ValueError("قیمت یکی از اقلام منو معتبر نیست.")
                qty = parse_int(raw.get("qty", 1), "تعداد", 1, MAX_QTY)
                lines.append({
                    "menu_item_id": item["id"], "name": item["name"],
                    "unit_price": item["price_toman"], "qty": qty,
                })
            calc = calculate_invoice(lines, discount)
            row = db.execute("SELECT COALESCE(MAX(number), ?) AS m FROM accounting_invoices",
                             (FIRST_INVOICE_NO - 1,)).fetchone()
            number = row["m"] + 1
            status = "نسیه" if payment == "نسیه" else "پرداخت‌شده"
            cur = db.execute(
                """INSERT INTO accounting_invoices
                (number, customer, order_type, subtotal, discount_percent, discount_amount,
                 tax, total, payment_method, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (number, customer, order_type, calc["subtotal"], calc["discount_percent"],
                 calc["discount_amount"], calc["tax"], calc["total"], payment, status, utc_now_str()),
            )
            invoice_id = cur.lastrowid
            for line in lines:
                db.execute(
                    """INSERT INTO accounting_invoice_items
                    (invoice_id, menu_item_id, name, unit_price, qty, line_total)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (invoice_id, line["menu_item_id"], line["name"], line["unit_price"],
                     line["qty"], line["unit_price"] * line["qty"]),
                )
            db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        created = db.execute("SELECT * FROM accounting_invoices WHERE number = ?", (number,)).fetchone()
        items = db.execute("SELECT * FROM accounting_invoice_items WHERE invoice_id = ? ORDER BY id",
                           (created["id"],)).fetchall()
        inv = invoice_from_row(created, items)
        if _wants_json():
            return jsonify(ok=True, invoice=inv, number=number,
                           invoice_url=url_for("accounting.invoices", q=str(number))), 201
        flash("فاکتور جدید با موفقیت ثبت شد", "ok")
        return redirect(url_for("accounting.invoices"))
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        if _wants_json():
            return jsonify(ok=False, error=str(exc)), 400
        flash(str(exc), "err")
        return redirect(url_for("accounting.invoices", modal="invoice"))


@bp.post("/invoices/new")
def create_invoice():
    return _create_invoice()


@bp.post("/invoices")
def create_invoice_collection():
    return _create_invoice()


@bp.post("/api/invoices")
def api_create_invoice():
    return _create_invoice()


def _expense_timestamp(raw):
    if not raw:
        return utc_now_str()
    s = to_ascii_digits(str(raw)).strip().replace("-", "/").replace(".", "/")
    match = re.fullmatch(r"(\d{3,4})/(\d{1,2})/(\d{1,2})", s)
    if not match:
        raise ValueError("تاریخ نامعتبر است. نمونه: ۱۴۰۵/۱۰/۰۵")
    try:
        jd = jdatetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        greg = jd.togregorian()
    except Exception:
        raise ValueError("تاریخ نامعتبر است. نمونه: ۱۴۰۵/۱۰/۰۵")
    return local_timestamp(greg, 12, 0)


def _create_expense():
    db = get_db()
    data = _request_data()
    try:
        title = str(data.get("title") or data.get("desc") or data.get("expDesc") or "").strip()
        if not title or len(title) > 120:
            raise ValueError("شرح هزینه را وارد کنید (حداکثر ۱۲۰ نویسه).")
        category = str(data.get("category") or data.get("expCat") or "").strip()
        if category not in EXPENSE_CATEGORIES:
            raise ValueError("دستهٔ هزینه نامعتبر است.")
        amount = parse_money(data.get("amount") or data.get("expAmount"), "مبلغ هزینه")
        if amount <= 0:
            raise ValueError("مبلغ هزینه باید بیشتر از صفر باشد.")
        payment = str(data.get("payment_method") or data.get("paymentMethod") or data.get("expPay") or "نقد").strip()
        if payment not in EXPENSE_PAYMENT_METHODS:
            raise ValueError("روش پرداخت هزینه نامعتبر است.")
        note = str(data.get("note") or "").strip()[:500]
        created_at = _expense_timestamp(data.get("date") or data.get("expenseDate") or data.get("expDate"))
        db.execute("BEGIN IMMEDIATE")
        insert_expense_record(db, title, category, amount, payment, note, created_at)
        db.execute("COMMIT")
        if _wants_json():
            row = db.execute("SELECT * FROM accounting_expenses ORDER BY id DESC LIMIT 1").fetchone()
            return jsonify(ok=True, expense=dict(row)), 201
        flash("هزینه جدید ثبت شد", "ok")
        return redirect(url_for("accounting.expenses"))
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        if _wants_json():
            return jsonify(ok=False, error=str(exc)), 400
        flash(str(exc), "err")
        return redirect(url_for("accounting.expenses", modal="expense"))
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


@bp.post("/expenses/new")
def create_expense():
    return _create_expense()


@bp.post("/expenses")
def create_expense_collection():
    return _create_expense()


@bp.post("/api/expenses")
def api_create_expense():
    return _create_expense()


@bp.post("/inventory/restock")
def restock_inventory_choice():
    try:
        item_id = parse_int(request.form.get("item_id"), "شناسهٔ کالا", 1, 10 ** 9)
    except ValueError as exc:
        flash(str(exc), "err")
        return redirect(url_for("accounting.inventory", modal="inventory"))
    return restock_inventory(item_id)


@bp.post("/inventory/<int:item_id>/restock")
def restock_inventory(item_id):
    db = get_db()
    try:
        qty = parse_int(request.form.get("qty") or request.args.get("qty"), "تعداد افزودن", 1, MAX_QTY)
        row = db.execute("SELECT * FROM accounting_inventory WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise ValueError("کالا یافت نشد.")
        if row["stock"] + qty > 10 ** 9:
            raise ValueError("موجودی از حد مجاز بیشتر نمی‌شود.")
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE accounting_inventory SET stock = stock + ?, updated_at = ? WHERE id = ?",
                   (qty, utc_now_str(), item_id))
        db.execute("COMMIT")
        flash(f"{fa_num(qty)} {row['unit']} به موجودی {row['name']} اضافه شد.", "ok")
    except ValueError as exc:
        flash(str(exc), "err")
    return redirect(url_for("accounting.inventory"))


@bp.post("/sync-pos")
def sync_pos_orders():
    """همگام‌سازی ایمن سفارش‌های تسویه‌شدهٔ پیش از این نسخه."""
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        count = sync_settled_pos_orders(db)
        db.execute("COMMIT")
        flash(f"{fa_num(count)} سفارش قدیمی به حسابداری منتقل شد.", "ok")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    return redirect(url_for("accounting.invoices"))


@bp.get("/api/state")
def api_state():
    return jsonify(
        ok=True, menu=get_menu_items(), invoices=get_invoices(), expenses=get_expenses(),
        inventory=get_inventory(), dashboard=dashboard_data(),
        reports=reports_data(), today=current_today_label(),
    )


@bp.get("/reports/export.csv")
def export_report_csv():
    try:
        year, month = parse_report_month(request.args.get("month", "").strip())
    except ValueError as exc:
        return Response(str(exc), status=400, content_type="text/plain; charset=utf-8")
    data = reports_data(year, month)
    output = io.StringIO()
    output.write("شماره فاکتور,مشتری,اقلام,مبلغ نهایی تومان,وضعیت\n")
    writer = csv.writer(output)
    start, end = month_bounds(data["year"], data["month"])
    for inv in get_invoices():
        if start <= inv["created_at"] < end:
            writer.writerow([inv["number"], inv["customer"], inv["items_text"], inv["total"], inv["status"]])
    return Response("\ufeff" + output.getvalue(), content_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=khatoon-report.csv",
                             "Cache-Control": "no-store"})
