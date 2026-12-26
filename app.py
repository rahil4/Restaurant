#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""سامانه مدیریت سفارش رستوران سنتی خاتون.

پشته: Python + Flask + SQLite + HTML/CSS/JS خالی
قابل اجرا در Termux اندروید و اوبونتو/WSL — بدون نیاز به اینترنت پس از نصب.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover - zoneinfo همیشه در پایتون ۳.۹+ هست
    ZoneInfo = None

import jdatetime
from flask import (Blueprint, Flask, Response, abort, current_app, flash, g,
                   jsonify, redirect, render_template, request, url_for)

from accounting import (
    bp as accounting_bp,
    init_accounting_db,
    settle_orders_with_accounting,
    current_today_label,
)
from management import bp as management_bp, init_management_db

# --------------------------------------------------------------------------- #
#  ثابت‌ها
# --------------------------------------------------------------------------- #
APP_NAME = "خاتون"
RESTAURANT_NAME = "رستوران سنتی خاتون"
BASE_DIR = Path(__file__).resolve().parent

MAX_QTY = 999                 # حداکثر تعداد هر غذا
MAX_ITEMS = 100               # حداکثر غذای متفاوت در یک سفارش
MAX_PRICE = 1_000_000_000     # حداکثر قیمت هر غذا (تومان)
MAX_MONEY = 10 ** 15          # سقف مبالغ بزرگ (تخفیف و جمع کل)
NAME_MIN, NAME_MAX = 2, 80
CATEGORY_MAX = 40
PAGE_SIZE = 20
MAX_CONTENT_LENGTH = 256 * 1024
FIRST_ORDER_NO = 1001
TABLE_COUNT = 24  # تعداد تخت‌های سالن

PHONE_RE = re.compile(r"^\+?[0-9]{8,15}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

MENU_SEED = [
    ("چلوکباب نگین‌دار", 850_000, "چلو"),
    ("خوراک بناب نگین‌دار", 650_000, "خوراک"),
    ("چلوکباب بناب", 800_000, "چلو"),
    ("خوراک بناب", 600_000, "خوراک"),
    ("چلو وزیری", 900_000, "چلو"),
    ("خوراک وزیری", 700_000, "خوراک"),
    ("چلو جوجه کباب مخصوص", 800_000, "چلو"),
    ("خوراک جوجه کباب مخصوص", 600_000, "خوراک"),
]

LANG = "en" if os.environ.get("KHATOON_LANG", "fa").strip().lower().startswith("en") else "fa"

# نام‌های کوتاه روزهای هفته (jdatetime ویژگی j_weekdays_short_fa ندارد؛ شنبه=۰)
WEEKDAYS_SHORT_FA = ["ش", "ی", "د", "س", "چ", "پ", "ج"]


def cli(msg_fa: str, msg_en: str = "") -> None:
    """پیام پیام‌رسان ترمینال (دو زبانه)."""
    print(msg_fa if LANG == "fa" else (msg_en or msg_fa))


# --------------------------------------------------------------------------- #
#  ارقام، مبالغ و متن
# --------------------------------------------------------------------------- #
_P2A = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_A2P = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_SEP = "٬"  # جداکنندهٔ هزارگان فارسی


def fa_num(value) -> str:
    """تبدیل ارقام یک مقدار به فارسی."""
    return str(value).translate(_A2P)


def to_ascii_digits(value) -> str:
    """تبدیل ارقام فارسی/عربی یک رشته به انگلیسی."""
    return (value or "").translate(_P2A)


def money(value) -> str:
    """نمایش مبلغ: رقم فارسی + جداکنندهٔ هزارگان."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    s = f"{abs(n):,}".replace(",", _SEP).translate(_A2P)
    return ("-" if n < 0 else "") + s


def parse_money(value, max_value: int = MAX_PRICE) -> int:
    """پذیرش مبلغ با ارقام فارسی/عربی و جداکنندهٔ هزارگان."""
    if value is None:
        raise ValueError("مبلغ نامعتبر است.")
    s = to_ascii_digits(str(value)).strip()
    s = re.sub(r"[٬,\s]", "", s)
    if not s or not re.fullmatch(r"\d+", s):
        raise ValueError("مبلغ نامعتبر است.")
    n = int(s)
    if n < 0 or n > max_value:
        raise ValueError("مبلغ خارج از محدوده است.")
    return n


def parse_int(value, lo: int, hi: int, label: str = "مقدار") -> int:
    s = to_ascii_digits(str(value if value is not None else "")).strip()
    if not re.fullmatch(r"\d+", s):
        raise ValueError(f"{label} نامعتبر است.")
    n = int(s)
    if n < lo or n > hi:
        raise ValueError(f"{label} باید بین {fa_num(lo)} تا {fa_num(hi)} باشد.")
    return n


def check_name(name: str) -> str:
    name = (name or "").strip()
    if not (NAME_MIN <= len(name) <= NAME_MAX):
        raise ValueError(f"نام باید بین {fa_num(NAME_MIN)} تا {fa_num(NAME_MAX)} نویسه باشد.")
    return name


def check_phone(phone: str) -> str:
    phone = to_ascii_digits((phone or "").strip())
    if phone and not PHONE_RE.fullmatch(phone):
        raise ValueError("شمارهٔ تلفن نامعتبر است. نمونه: ۰۹۱۲۱۲۳۴۵۶۷")
    return phone


def search_key(s) -> str:
    """کلید جست‌وجوی نرمال‌شده: بدون حساسیت به فاصله، نیم‌فاصله و نوع «ی/ک»."""
    s = to_ascii_digits(s or "")
    s = s.replace("ي", "ی").replace("ك", "ک")
    s = s.replace("أ", "ا").replace("إ", "ا").replace("ة", "ه").replace("ى", "ی")
    s = s.replace("\u200c", "").replace("\u200d", "")  # نیم‌فاصله و پیوسته‌ساز
    s = re.sub(r"\s+", "", s)
    return s.casefold()


# --------------------------------------------------------------------------- #
#  زمان و تقویم شمسی
# --------------------------------------------------------------------------- #
TZ_NAME = os.environ.get("KHATOON_TZ", "Asia/Tehran")


def get_tz():
    if ZoneInfo is not None:
        try:
            return ZoneInfo(TZ_NAME)
        except Exception:
            pass
    if TZ_NAME == "Asia/Tehran":
        return timezone(timedelta(hours=3, minutes=30))  # ایران بدون تغییر ساعت
    return timezone.utc


def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def ts_epoch(ts: str) -> int:
    """تبدیل مهر زمانی UTC به ثانیهٔ epoch (برای تایمرهای زنده)."""
    return int(datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp())


def ts_to_local(ts: str):
    if not ts:
        return None
    dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return dt.astimezone(get_tz())


def local_today_jalali():
    return jdatetime.date.fromgregorian(date=datetime.now(get_tz()).date())


def parse_jalali(text: str) -> "jdatetime.date":
    """تحلیل تاریخ شمسی YYYY/MM/DD (با ارقام فارسی/عربی). نامعتبر → ValueError."""
    s = to_ascii_digits(text or "").strip()
    s = s.replace("-", "/").replace(".", "/")
    m = re.fullmatch(r"(\d{3,4})/(\d{1,2})/(\d{1,2})", s)
    if not m:
        raise ValueError("تاریخ نامعتبر است.")
    return jdatetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


J_MONTHS_FA = list(getattr(jdatetime.date, "j_months_fa", [
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]))
J_WEEKDAYS_FA = list(getattr(jdatetime.date, "j_weekdays_fa", [
    "شنبه", "یک\u200cشنبه", "دوشنبه", "سه\u200cشنبه", "چهارشنبه", "پنج\u200cشنبه", "جمعه"]))


def jalali_parts(dt) -> dict:
    jd = jdatetime.date.fromgregorian(date=dt.date())
    date_str = f"{fa_num(jd.year)}/{fa_num(f'{jd.month:02d}')}/{fa_num(f'{jd.day:02d}')}"
    time_str = f"{fa_num(f'{dt.hour:02d}')}:{fa_num(f'{dt.minute:02d}')}"
    return {
        "date": date_str,
        "time": time_str,
        "long": f"{J_WEEKDAYS_FA[jd.weekday()]} {fa_num(jd.day)} {J_MONTHS_FA[jd.month - 1]} {fa_num(jd.year)}، "
                f"{time_str}",
    }


# --------------------------------------------------------------------------- #
#  پایگاه داده
# --------------------------------------------------------------------------- #
DEFAULT_DB = BASE_DIR / "khatoon.db"

MIGRATIONS = [
    """
    CREATE TABLE IF NOT EXISTS app_meta (
        key   TEXT PRIMARY KEY,
        value TEXT
    );
    CREATE TABLE IF NOT EXISTS foods (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        name       TEXT    NOT NULL CHECK (length(name) BETWEEN 2 AND 80),
        price      INTEGER NOT NULL CHECK (price >= 0 AND price <= 1000000000),
        category   TEXT    NOT NULL DEFAULT '',
        is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at TEXT    NOT NULL,
        updated_at TEXT    NOT NULL
    );
    CREATE TABLE IF NOT EXISTS customers (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        name       TEXT NOT NULL CHECK (length(name) BETWEEN 2 AND 80),
        phone      TEXT NOT NULL DEFAULT '',
        skey       TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS orders (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        order_no      INTEGER NOT NULL UNIQUE,
        token         TEXT NOT NULL UNIQUE,
        customer_id   INTEGER REFERENCES customers(id) ON DELETE SET NULL,
        customer_name TEXT NOT NULL DEFAULT '',
        skey          TEXT NOT NULL DEFAULT '',
        subtotal      INTEGER NOT NULL CHECK (subtotal >= 0),
        discount      INTEGER NOT NULL CHECK (discount >= 0 AND discount <= subtotal),
        total         INTEGER NOT NULL CHECK (total = subtotal - discount),
        created_at    TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS order_items (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id   INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
        food_id    INTEGER REFERENCES foods(id) ON DELETE SET NULL,
        food_name  TEXT NOT NULL,
        unit_price INTEGER NOT NULL CHECK (unit_price >= 0),
        qty        INTEGER NOT NULL CHECK (qty > 0),
        line_total INTEGER NOT NULL CHECK (line_total = unit_price * qty)
    );
    CREATE INDEX IF NOT EXISTS idx_orders_no       ON orders(order_no);
    CREATE INDEX IF NOT EXISTS idx_orders_created  ON orders(created_at);
    CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id);
    CREATE INDEX IF NOT EXISTS idx_orders_skey     ON orders(skey);
    CREATE INDEX IF NOT EXISTS idx_items_order     ON order_items(order_id);
    CREATE INDEX IF NOT EXISTS idx_customers_skey  ON customers(skey);
    CREATE INDEX IF NOT EXISTS idx_foods_active    ON foods(is_active, sort_order);
    """,
    # نسخهٔ ۲: مدیریت سالن و تخت‌ها + تسویهٔ فاکتورها
    """
    CREATE TABLE IF NOT EXISTS table_sessions (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        table_no  INTEGER NOT NULL CHECK (table_no BETWEEN 1 AND 24),
        opened_at TEXT    NOT NULL,
        closed_at TEXT
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_open
        ON table_sessions(table_no) WHERE closed_at IS NULL;
    CREATE INDEX IF NOT EXISTS idx_sessions_table ON table_sessions(table_no);
    ALTER TABLE orders ADD COLUMN session_id INTEGER REFERENCES table_sessions(id) ON DELETE SET NULL;
    ALTER TABLE orders ADD COLUMN settled_at TEXT;
    CREATE INDEX IF NOT EXISTS idx_orders_session ON orders(session_id);
    """,
    # نسخهٔ ۳: ثبت کاربر صندوق مسئول سفارش (اختیاری برای سازگاری API قدیم)
    """
    ALTER TABLE orders ADD COLUMN cashier_user_id INTEGER;
    ALTER TABLE orders ADD COLUMN cashier_name TEXT NOT NULL DEFAULT '';
    CREATE INDEX IF NOT EXISTS idx_orders_cashier ON orders(cashier_user_id);
    """,
]


def db_diagnostics(path) -> str:
    """گزارش دو زبانهٔ علت خرابی پایگاه داده."""
    p = Path(path)
    parts = [f"path={p}"]
    try:
        st = p.parent.stat()
        parts.append(f"dir_mode={oct(st.st_mode & 0o777)} uid={st.st_uid}")
    except Exception as e:
        parts.append(f"dir_stat_error={e}")
    try:
        probe = p.parent / f".khatoon-write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        parts.append("write_test=ok")
    except Exception as e:
        parts.append(f"write_test=FAIL({e})")
    try:
        usage = shutil.disk_usage(p.parent)
        parts.append(f"free={usage.free // (1024 * 1024)}MB")
    except Exception:
        pass
    return ", ".join(parts)


def resolve_db_path():
    """مسیر پایگاه داده با پشتیبان امن (پوشهٔ کاربر) هنگام خطای unable to open database file."""
    env = os.environ.get("KHATOON_DB")
    if env:
        return Path(env).expanduser(), None

    if DEFAULT_DB.exists():
        return DEFAULT_DB, None  # فایل موجود → هرگز مسیر عوض نمی‌شود

    try:
        conn = sqlite3.connect(str(DEFAULT_DB))
        conn.execute("PRAGMA user_version")
        conn.close()
        return DEFAULT_DB, None
    except sqlite3.Error:
        alt = Path.home() / ".local" / "share" / "khatoon" / "khatoon.db"
        try:
            alt.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(alt))
            conn.execute("PRAGMA user_version")
            conn.close()
        except sqlite3.Error as e:
            raise RuntimeError(
                "ساخت پایگاه داده ممکن نشد / Cannot create database file.\n"
                f"  primary: {db_diagnostics(DEFAULT_DB)}\n"
                f"  fallback: {db_diagnostics(alt)}\n  error: {e}"
            ) from e
        warn = (
            "هشدار: پوشهٔ برنامه قابل نوشتن نیست؛ پایگاه داده در مسیر کاربر ذخیره می‌شود.\n"
            f"  WARNING: app dir not writable; using user data dir.\n  ({db_diagnostics(DEFAULT_DB)})"
        )
        return alt, warn


def init_db(db: sqlite3.Connection) -> None:
    """مهاجرت‌های نسخه‌بندی‌شده با PRAGMA user_version + درج اولیهٔ منو (فقط یک بار)."""
    cur = db.execute("PRAGMA user_version")
    version = cur.fetchone()[0]
    for idx, script in enumerate(MIGRATIONS, start=1):
        if version < idx:
            db.executescript(script)
            db.execute(f"PRAGMA user_version = {idx}")
            db.commit()
            version = idx

    row = db.execute("SELECT value FROM app_meta WHERE key = 'menu_seeded'").fetchone()
    if not row:
        now = utc_now_str()
        for i, (name, price, category) in enumerate(MENU_SEED):
            db.execute(
                "INSERT INTO foods (name, price, category, is_active, sort_order, created_at, updated_at)"
                " VALUES (?, ?, ?, 1, ?, ?, ?)",
                (name, price, category, i, now, now),
            )
        db.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('menu_seeded', ?)", (now,))
        db.commit()


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DB_PATH"], timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        g.db = conn
    return g.db


# --------------------------------------------------------------------------- #
#  مسیرها
# --------------------------------------------------------------------------- #
bp = Blueprint("main", __name__)


def safe_next(url: str, default: str = "/") -> str:
    """محافظت در برابر open redirect در پارامتر next."""
    if url and url.startswith("/") and not url.startswith("//") and not url.startswith("/\\"):
        return url
    return default


def wants_json() -> bool:
    """آیا درخواست از fetch (JS) آمده و پاسخ JSON می‌خواهد؟"""
    return request.headers.get("X-Requested-With") == "fetch"


def _settlement_payment_method(data=None) -> str:
    data = data or {}
    raw = data.get("payment_method") or request.values.get("payment_method") or "نقد"
    raw = str(raw).strip()
    if raw not in ("نقد", "کارت بانکی"):
        raise ValueError("روش پرداخت صندوق باید نقد یا کارت بانکی باشد.")
    return raw


def _session_from_request(db, table_no, raw_session=None):
    """نشست درخواستی را از پارامتر جلسهٔ تخت پیدا می‌کند.

    اگر جلسه مشخص نشده باشد، نشست باز ترجیح داده می‌شود و در غیر این صورت
    آخرین نشست همان تخت (برای دیدن فاکتور نهایی بسته‌شده) انتخاب می‌شود.
    """
    if raw_session is None:
        raw_session = request.values.get("session_id") or request.values.get("session")
    if raw_session not in (None, "", 0, "0"):
        try:
            sid = parse_int(raw_session, 1, 10 ** 9, "نشست تخت")
        except ValueError:
            abort(400)
        session = db.execute(
            "SELECT * FROM table_sessions WHERE id = ? AND table_no = ?",
            (sid, table_no),
        ).fetchone()
    else:
        session = db.execute(
            "SELECT * FROM table_sessions WHERE table_no = ?"
            " ORDER BY (closed_at IS NULL) DESC, id DESC LIMIT 1",
            (table_no,),
        ).fetchone()
    if session is None:
        abort(404)
    return session


def _table_invoice_data(db, session):
    """همهٔ سفارش‌های یک نشست تخت + اقلام و جمع‌های فاکتور تجمیعی.

    سفارش‌های تسویه‌شده عمداً فیلتر نمی‌شوند؛ آن‌ها نیز در فاکتور نهایی
    تخت لحاظ می‌شوند. مبالغ تسویه‌شده جداگانه نگهداری می‌شود تا دوباره
    دریافت نشوند.
    """
    rows = db.execute(
        "SELECT * FROM orders WHERE session_id = ? ORDER BY id", (session["id"],)
    ).fetchall()
    orders = []
    sums = {
        "count": 0, "subtotal": 0, "discount": 0, "total": 0,
        "settled": 0, "due": 0, "settled_count": 0, "due_count": 0,
    }
    for row in rows:
        items = db.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (row["id"],)
        ).fetchall()
        order = dict(row)
        order["items"] = items
        orders.append(order)
        sums["count"] += 1
        sums["subtotal"] += row["subtotal"]
        sums["discount"] += row["discount"]
        sums["total"] += row["total"]
        if row["settled_at"]:
            sums["settled"] += row["total"]
            sums["settled_count"] += 1
        else:
            sums["due"] += row["total"]
            sums["due_count"] += 1
    return orders, sums


# --- صفحهٔ شروع و ورودی ماژول‌ها ------------------------------------------- #
@bp.route("/")
def index():
    db = get_db()
    open_count = db.execute(
        "SELECT COUNT(*) FROM table_sessions WHERE closed_at IS NULL"
    ).fetchone()[0]
    pos_invoice_count = db.execute(
        "SELECT COUNT(*) FROM accounting_invoices WHERE source_type = 'pos_order'"
    ).fetchone()[0]
    return render_template("home.html", open_count=open_count,
                           pos_invoice_count=pos_invoice_count)


# --- صندوق: سالن و تخت‌ها -------------------------------------------------- #
@bp.route("/pos")
@bp.route("/tables")
def pos_index():
    db = get_db()
    now_epoch = int(datetime.now(timezone.utc).timestamp())
    open_sessions = db.execute(
        "SELECT * FROM table_sessions WHERE closed_at IS NULL"
    ).fetchall()
    by_table = {s["table_no"]: s for s in open_sessions}
    closed_sessions = db.execute(
        "SELECT * FROM table_sessions WHERE closed_at IS NOT NULL ORDER BY id DESC"
    ).fetchall()
    last_closed_by_table = {}
    for s in closed_sessions:
        last_closed_by_table.setdefault(s["table_no"], s)
    tables = []
    for n in range(1, TABLE_COUNT + 1):
        s = by_table.get(n)
        tables.append({"no": n, "session": s,
                       "last_session": last_closed_by_table.get(n),
                       "opened_epoch": ts_epoch(s["opened_at"]) if s else 0})
    return render_template("tables.html", tables=tables,
                           now_epoch=now_epoch, open_count=len(open_sessions))


@bp.post("/tables/<int:table_no>/open")
def table_open(table_no: int):
    """باز کردن تخت: ثبت ساعت ورود مشتری و شروع تایمر."""
    if not 1 <= table_no <= TABLE_COUNT:
        abort(404)
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute(
            "SELECT id FROM table_sessions WHERE table_no = ? AND closed_at IS NULL",
            (table_no,),
        ).fetchone()
        if row is None:
            db.execute(
                "INSERT INTO table_sessions (table_no, opened_at) VALUES (?, ?)",
                (table_no, utc_now_str()),
            )
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    url = url_for("main.table_detail", table_no=table_no)
    if wants_json():
        return jsonify(ok=True, url=url)
    return redirect(url)


@bp.route("/tables/<int:table_no>")
def table_detail(table_no: int):
    """پنجرهٔ تخت: وضعیت، تایمر، سفارش‌ها و تسویه."""
    if not 1 <= table_no <= TABLE_COUNT:
        abort(404)
    db = get_db()
    session = db.execute(
        "SELECT * FROM table_sessions WHERE table_no = ? AND closed_at IS NULL",
        (table_no,),
    ).fetchone()
    orders = []
    sums = {
        "count": 0, "total": 0, "settled": 0, "due": 0,
        "settled_count": 0, "due_count": 0,
    }
    last_session = None
    if session is not None:
        orders = db.execute(
            "SELECT * FROM orders WHERE session_id = ? ORDER BY id", (session["id"],)
        ).fetchall()
        for o in orders:
            sums["count"] += 1
            sums["total"] += o["total"]
            if o["settled_at"]:
                sums["settled"] += o["total"]
                sums["settled_count"] += 1
            else:
                sums["due"] += o["total"]
                sums["due_count"] += 1
    else:
        # پس از بستن تخت، لینک فاکتور نهایی آن نشست همچنان در دسترس باشد.
        last_session = db.execute(
            "SELECT * FROM table_sessions WHERE table_no = ? ORDER BY id DESC LIMIT 1",
            (table_no,),
        ).fetchone()
    return render_template(
        "table_detail.html",
        table_no=table_no, session=session, orders=orders, sums=sums,
        last_session=last_session,
        now_epoch=int(datetime.now(timezone.utc).timestamp()),
        opened_epoch=ts_epoch(session["opened_at"]) if session else 0,
    )


@bp.post("/tables/<int:table_no>/close")
def table_close(table_no: int):
    """بستن تخت و در صورت وجود سفارش، نمایش فاکتور نهایی تجمیعی."""
    if not 1 <= table_no <= TABLE_COUNT:
        abort(404)
    db = get_db()
    detail_url = url_for("main.table_detail", table_no=table_no)
    session = db.execute(
        "SELECT * FROM table_sessions WHERE table_no = ? AND closed_at IS NULL",
        (table_no,),
    ).fetchone()
    if session is None:
        flash("این تخت باز نیست.", "err")
        return redirect(detail_url)

    # اگر نشست از صفحهٔ قدیمی ارسال شده باشد، نباید نشست جدیدِ همان تخت بسته شود.
    raw_session = request.form.get("session_id") or request.args.get("session_id")
    if raw_session not in (None, "", 0, "0"):
        try:
            requested_sid = parse_int(raw_session, 1, 10 ** 9, "نشست تخت")
        except ValueError:
            abort(400)
        if requested_sid != session["id"]:
            flash("نشست تخت با صفحه هم‌خوانی ندارد.", "err")
            return redirect(detail_url)
    session_id = session["id"]
    invoice_url = url_for("main.table_invoice", table_no=table_no, session_id=session_id)

    # با settle=1 می‌توان همهٔ سفارش‌ها را در همان تراکنش تسویه و تخت را بست.
    # درخواست عادی بستن تخت همچنان فقط زمانی مجاز است که همه تسویه شده باشند.
    settle_all = request.form.get("settle") == "1"
    db.execute("BEGIN IMMEDIATE")
    try:
        current = db.execute(
            "SELECT * FROM table_sessions WHERE id = ? AND table_no = ?",
            (session_id, table_no),
        ).fetchone()
        if current is None or current["closed_at"]:
            db.execute("ROLLBACK")
            flash("این تخت قبلاً بسته شده است.", "err")
            return redirect(invoice_url)

        now = utc_now_str()
        if settle_all:
            order_ids = [row[0] for row in db.execute(
                "SELECT id FROM orders WHERE session_id = ? AND settled_at IS NULL ORDER BY id",
                (session_id,),
            ).fetchall()]
            settle_orders_with_accounting(
                db, order_ids, now, _settlement_payment_method(request.form)
            )
        unsettled = db.execute(
            "SELECT COUNT(*) AS c FROM orders"
            " WHERE session_id = ? AND settled_at IS NULL",
            (session_id,),
        ).fetchone()["c"]
        order_count = db.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE session_id = ?", (session_id,)
        ).fetchone()["c"]
        if unsettled:
            db.execute("ROLLBACK")
            flash("پیش از بستن تخت باید همهٔ سفارش‌ها تسویه شوند.", "err")
        else:
            db.execute(
                "UPDATE table_sessions SET closed_at = ? WHERE id = ?",
                (now, session_id),
            )
            db.execute("COMMIT")
            if settle_all and order_count:
                flash("همهٔ سفارش‌ها تسویه و تخت بسته شد. فاکتور نهایی آماده است.", "ok")
            elif order_count:
                flash("تخت بسته و آزاد شد. فاکتور نهایی آماده است.", "ok")
            else:
                flash("تخت بسته و آزاد شد.", "ok")
            if order_count:
                return redirect(invoice_url)
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    return redirect(detail_url)


@bp.route("/tables/<int:table_no>/invoice")
def table_invoice(table_no: int):
    """فاکتور چاپی تجمیعی همهٔ سفارش‌های یک نشست تخت."""
    if not 1 <= table_no <= TABLE_COUNT:
        abort(404)
    db = get_db()
    session = _session_from_request(db, table_no)
    orders, sums = _table_invoice_data(db, session)
    invoice_date = session["closed_at"] or (
        orders[-1]["created_at"] if orders else session["opened_at"]
    )
    return render_template(
        "table_invoice.html",
        table_no=table_no, session=session, orders=orders, sums=sums,
        invoice_date=invoice_date,
    )


@bp.post("/tables/<int:table_no>/settle")
def table_settle(table_no: int):
    """تسویهٔ اتمیک همهٔ سفارش‌های تسویه‌نشدهٔ یک نشست تخت."""
    if not 1 <= table_no <= TABLE_COUNT:
        abort(404)
    json_data = request.get_json(silent=True) if request.is_json else {}
    if not isinstance(json_data, dict):
        json_data = {}
    raw_session = (
        json_data.get("session_id") or request.values.get("session_id")
        or request.values.get("session")
    )
    db = get_db()
    session = _session_from_request(db, table_no, raw_session)
    session_id = session["id"]
    invoice_url = url_for("main.table_invoice", table_no=table_no, session_id=session_id)
    table_url = url_for("main.table_detail", table_no=table_no)
    raw_next = request.form.get("next")
    if raw_next is None and isinstance(json_data.get("next"), str):
        raw_next = json_data.get("next")
    nxt = safe_next(raw_next, invoice_url)

    db.execute("BEGIN IMMEDIATE")
    try:
        current = db.execute(
            "SELECT id FROM table_sessions WHERE id = ? AND table_no = ?",
            (session_id, table_no),
        ).fetchone()
        if current is None:
            db.execute("ROLLBACK")
            abort(404)
        now = utc_now_str()
        order_ids = [row[0] for row in db.execute(
            "SELECT id FROM orders WHERE session_id = ? AND settled_at IS NULL ORDER BY id",
            (session_id,),
        ).fetchall()]
        settled_count = settle_orders_with_accounting(
            db, order_ids, now, _settlement_payment_method(json_data)
        )
        total_count = db.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE session_id = ?", (session_id,)
        ).fetchone()["c"]
        already_settled_count = total_count - settled_count
        db.execute("COMMIT")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        if wants_json() or request.is_json:
            return jsonify(ok=False, error=str(exc)), 400
        flash(str(exc), "err")
        return redirect(nxt)
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise

    if settled_count:
        flash(f"{fa_num(settled_count)} سفارش تسویه و مبلغ آنها دریافت شد.", "ok")
    elif total_count:
        flash("همهٔ سفارش‌های این تخت قبلاً تسویه شده‌اند.", "ok")
    else:
        flash("سفارشی برای تسویه وجود ندارد.", "ok")

    if wants_json() or request.is_json:
        return jsonify(
            ok=True, session_id=session_id, settled_count=settled_count,
            already_settled_count=already_settled_count,
            invoice_url=invoice_url, table_url=table_url,
        )
    return redirect(nxt)


# --- ثبت سفارش ------------------------------------------------------------- #
@bp.route("/order")
def order_page():
    db = get_db()
    foods = db.execute(
        "SELECT * FROM foods WHERE is_active = 1 ORDER BY sort_order, id"
    ).fetchall()
    session = None
    raw = (request.args.get("session") or "").strip()
    if raw:
        try:
            sid = parse_int(raw, 1, 10 ** 9, "تخت")
        except ValueError:
            sid = 0
        session = db.execute(
            "SELECT * FROM table_sessions WHERE id = ? AND closed_at IS NULL", (sid,)
        ).fetchone()
        if session is None:
            flash("تخت باز نیست یا یافت نشد.", "err")
            return redirect(url_for("main.pos_index"))
    cashier_users = db.execute(
        "SELECT id, full_name, username, role FROM management_users"
        " WHERE is_active = 1 AND role IN ('کاربر صندوق', 'مدیر') ORDER BY full_name"
    ).fetchall()
    return render_template("order.html", foods=foods, session=session,
                           cashier_users=cashier_users)


@bp.post("/api/orders")
def api_orders():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        data = {}
    db = get_db()

    # ۱) توکن یکتا: جلوگیری از ثبت تکراری سفارش
    token = str(data.get("token") or "").strip()
    if not TOKEN_RE.fullmatch(token):
        return jsonify(ok=False, error="توکن فرم نامعتبر است. صفحه را دوباره باز کنید."), 400

    # سفارش مربوط به تخت (اختیاری)
    session = None
    session_id = data.get("session_id")
    if session_id not in (None, "", 0, "0"):
        try:
            sid = parse_int(session_id, 1, 10 ** 9, "تخت")
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        session = db.execute(
            "SELECT * FROM table_sessions WHERE id = ? AND closed_at IS NULL", (sid,)
        ).fetchone()
        if session is None:
            return jsonify(ok=False, error="تخت باز نیست یا بسته شده است."), 400
        session_id = session["id"]
    else:
        session_id = None

    db.execute("BEGIN IMMEDIATE")
    try:
        # تخت را درون همان تراکنش دوباره بررسی می‌کنیم تا هم‌زمان با بستن تخت،
        # سفارشی به نشست بسته‌شده اضافه نشود.
        if session_id is not None:
            session = db.execute(
                "SELECT * FROM table_sessions WHERE id = ? AND closed_at IS NULL",
                (session_id,),
            ).fetchone()
            if session is None:
                raise ValueError("تخت باز نیست یا بسته شده است.")
        existing = db.execute("SELECT * FROM orders WHERE token = ?", (token,)).fetchone()
        if existing:
            db.execute("COMMIT")
            return jsonify(ok=True, created=False, order_id=existing["id"],
                           order_no=existing["order_no"],
                           invoice_url=url_for("main.invoice", order_no=existing["order_no"]))

        # ۲) اقلام
        items_in = data.get("items") or []
        if not isinstance(items_in, list) or not items_in:
            raise ValueError("حداقل یک غذا انتخاب کنید.")
        if len(items_in) > MAX_ITEMS:
            raise ValueError(f"حداکثر {fa_num(MAX_ITEMS)} غذای متفاوت مجاز است.")

        qty_map = {}
        for it in items_in:
            if not isinstance(it, dict):
                raise ValueError("اقلام سفارش نامعتبر است.")
            food_id = parse_int(it.get("food_id"), 1, 10 ** 9, "شناسهٔ غذا")
            qty = parse_int(it.get("qty"), 1, MAX_QTY, "تعداد")
            qty_map[food_id] = qty_map.get(food_id, 0) + qty
            if qty_map[food_id] > MAX_QTY:
                raise ValueError(f"حداکثر تعداد هر غذا {fa_num(MAX_QTY)} است.")

        placeholders = ",".join("?" * len(qty_map))
        foods = db.execute(
            f"SELECT id, name, price, is_active FROM foods WHERE id IN ({placeholders})",
            list(qty_map),
        ).fetchall()
        food_map = {f["id"]: f for f in foods}
        if len(food_map) != len(qty_map):
            raise ValueError("یکی از غذاها یافت نشد.")

        subtotal = 0
        lines = []
        for food_id, qty in qty_map.items():
            f = food_map[food_id]
            if not f["is_active"]:
                raise ValueError(f"غذای «{f['name']}» فعال نیست و قابل سفارش نیست.")
            line_total = f["price"] * qty
            subtotal += line_total
            lines.append((food_id, f["name"], f["price"], qty, line_total))

        # ۳) تخفیف
        discount = parse_money(data.get("discount", 0) or 0, MAX_MONEY)
        if discount > subtotal:
            raise ValueError("تخفیف نمی‌تواند بیشتر از جمع سفارش باشد.")
        total = subtotal - discount

        # ۴) مشتری
        customer_id = data.get("customer_id")
        try:
            customer_id = int(customer_id) if customer_id not in (None, "") else None
        except (TypeError, ValueError):
            customer_id = None
        if customer_id is not None:
            if not db.execute("SELECT 1 FROM customers WHERE id = ?", (customer_id,)).fetchone():
                raise ValueError("مشتری انتخاب‌شده یافت نشد.")

        raw_name = (data.get("customer_name") or "").strip()
        customer_name = check_name(raw_name) if raw_name else ""  # نام مشتری اختیاری است
        phone = check_phone(data.get("customer_phone") or "")

        if customer_id is None and customer_name:
            # اتصال خودکار فقط وقتی نام دقیقاً با یک مشتری یکسان باشد
            matches = db.execute(
                "SELECT id FROM customers WHERE skey = ?", (search_key(customer_name),)
            ).fetchall()
            if len(matches) == 1:
                customer_id = matches[0]["id"]

        save_customer = str(data.get("save_customer") or "").lower() in ("1", "true", "yes", "on")
        if customer_id is None and save_customer and customer_name:
            cur = db.execute(
                "INSERT INTO customers (name, phone, skey, created_at) VALUES (?, ?, ?, ?)",
                (customer_name, phone, search_key(customer_name), utc_now_str()),
            )
            customer_id = cur.lastrowid

        # ۵) کاربر صندوق اختیاری، برای ردگیری مسئول ثبت سفارش
        cashier_user_id = None
        cashier_name = ""
        raw_cashier = data.get("cashier_user_id")
        if raw_cashier not in (None, "", 0, "0"):
            cashier_user_id = parse_int(raw_cashier, 1, 10 ** 9, "شناسهٔ کاربر صندوق")
            cashier = db.execute(
                "SELECT id, full_name FROM management_users"
                " WHERE id = ? AND is_active = 1 AND role IN ('کاربر صندوق', 'مدیر')",
                (cashier_user_id,),
            ).fetchone()
            if cashier is None:
                raise ValueError("کاربر صندوق انتخاب‌شده فعال نیست یا نقش مجاز ندارد.")
            cashier_name = cashier["full_name"]

        # ۶) ثبت اتمیک سفارش
        now = utc_now_str()
        row = db.execute("SELECT COALESCE(MAX(order_no), ?) AS m FROM orders", (FIRST_ORDER_NO - 1,)).fetchone()
        order_no = row["m"] + 1
        cur = db.execute(
            "INSERT INTO orders (order_no, token, customer_id, customer_name, skey,"
            " subtotal, discount, total, created_at, session_id, cashier_user_id, cashier_name)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (order_no, token, customer_id, customer_name, search_key(customer_name),
             subtotal, discount, total, now, session_id, cashier_user_id, cashier_name),
        )
        order_id = cur.lastrowid
        for food_id, name, unit_price, qty, line_total in lines:
            db.execute(
                "INSERT INTO order_items (order_id, food_id, food_name, unit_price, qty, line_total)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (order_id, food_id, name, unit_price, qty, line_total),
            )
        db.execute("COMMIT")
    except ValueError as e:
        db.execute("ROLLBACK")
        return jsonify(ok=False, error=str(e)), 400
    except Exception:
        db.execute("ROLLBACK")
        raise

    resp = {"ok": True, "created": True, "order_id": order_id, "order_no": order_no,
            "invoice_url": url_for("main.invoice", order_no=order_no)}
    if session is not None:
        resp["table_url"] = url_for("main.table_detail", table_no=session["table_no"])
    return jsonify(resp), 201


@bp.get("/api/customers")
def api_customers():
    q = (request.args.get("q") or "").strip()
    try:
        limit = int(request.args.get("limit", 8))
    except ValueError:
        limit = 8
    limit = max(1, min(limit, 50))
    db = get_db()
    if q:
        rows = db.execute(
            "SELECT id, name, phone FROM customers WHERE skey LIKE ? ORDER BY name LIMIT ?",
            (f"%{search_key(q)}%", limit),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT id, name, phone FROM customers ORDER BY name LIMIT ?", (limit,)
        ).fetchall()
    return jsonify(ok=True, customers=[dict(r) for r in rows])


@bp.get("/api/jalali-month")
def api_jalali_month():
    try:
        year = parse_int(request.args.get("year"), 1178, 1500, "سال")
        month = parse_int(request.args.get("month"), 1, 12, "ماه")
    except ValueError as e:
        return jsonify(ok=False, error=str(e)), 400

    first = jdatetime.date(year, month, 1)
    g0 = first.togregorian()
    ny, nm = (year, month + 1) if month < 12 else (year + 1, 1)
    g1 = jdatetime.date(ny, nm, 1).togregorian()
    days = (g1 - g0).days
    first_weekday = (g0.weekday() + 2) % 7  # شنبه = ۰

    today = local_today_jalali()
    prev_y, prev_m = (year, month - 1) if month > 1 else (year - 1, 12)
    next_y, next_m = (year, month + 1) if month < 12 else (year + 1, 1)
    return jsonify(
        ok=True, year=year, month=month, days=days, first_weekday=first_weekday,
        month_name=J_MONTHS_FA[month - 1],
        weekdays=WEEKDAYS_SHORT_FA,
        today={"year": today.year, "month": today.month, "day": today.day},
        prev={"year": prev_y, "month": prev_m},
        next={"year": next_y, "month": next_m},
    )


# --- سوابق سفارش ----------------------------------------------------------- #
@bp.route("/orders")
def orders_list():
    q = (request.args.get("q") or "").strip()
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1

    where, params = "", []
    if q:
        aq = to_ascii_digits(q)
        if re.fullmatch(r"\d+", aq):
            where = "WHERE o.order_no = ?"
            params.append(int(aq))
        else:
            where = "WHERE o.skey LIKE ?"
            params.append(f"%{search_key(q)}%")

    db = get_db()
    total = db.execute(f"SELECT COUNT(*) AS c FROM orders o {where}", params).fetchone()["c"]
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    rows = db.execute(
        f"SELECT o.*, s.table_no AS table_no FROM orders o"
        f" LEFT JOIN table_sessions s ON s.id = o.session_id"
        f" {where} ORDER BY o.id DESC LIMIT ? OFFSET ?",
        params + [PAGE_SIZE, (page - 1) * PAGE_SIZE],
    ).fetchall()
    return render_template("orders.html", rows=rows, q=q, page=page, pages=pages, total=total)


@bp.route("/orders/<int:order_no>/invoice")
def invoice(order_no: int):
    db = get_db()
    order = db.execute(
        "SELECT o.*, s.table_no AS table_no FROM orders o"
        " LEFT JOIN table_sessions s ON s.id = o.session_id"
        " WHERE o.order_no = ?",
        (order_no,),
    ).fetchone()
    if order is None:
        abort(404)
    items = db.execute(
        "SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order["id"],)
    ).fetchall()
    return render_template("invoice.html", order=order, items=items)


@bp.route("/orders/<int:order_no>/edit", methods=["GET", "POST"])
def order_edit(order_no: int):
    """ویرایش فاکتور: تغییر اقلام، تعداد، تخفیف و نام مشتری."""
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE order_no = ?", (order_no,)).fetchone()
    if order is None:
        abort(404)

    # فاکتور تسویه‌شده یا سفارش تخت بسته، قابل ویرایش نیست
    blocked = None
    if order["settled_at"]:
        blocked = "فاکتور تسویه‌شده قابل ویرایش نیست."
    elif order["session_id"]:
        sess = db.execute(
            "SELECT closed_at FROM table_sessions WHERE id = ?", (order["session_id"],)
        ).fetchone()
        if sess is not None and sess["closed_at"]:
            blocked = "تخت بسته شده و این سفارش قابل ویرایش نیست."
    if blocked:
        if request.method == "POST":
            return jsonify(ok=False, error=blocked), 400
        flash(blocked, "err")
        return redirect(url_for("main.invoice", order_no=order_no))

    if request.method == "GET":
        items = db.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order["id"],)
        ).fetchall()
        foods = db.execute(
            "SELECT * FROM foods WHERE is_active = 1 ORDER BY sort_order, id"
        ).fetchall()
        return render_template("order_edit.html", order=order, items=items, foods=foods)

    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        data = {}

    db.execute("BEGIN IMMEDIATE")
    try:
        rows = db.execute(
            "SELECT * FROM order_items WHERE order_id = ?", (order["id"],)
        ).fetchall()
        by_food = {r["food_id"]: r for r in rows if r["food_id"] is not None}
        orphan_ids = {r["id"] for r in rows if r["food_id"] is None}

        # خطوطی که باید حذف شوند (فقط خطوط بدون غذا نیاز به حذف صریح دارند)
        remove_ids = set()
        raw_remove = data.get("remove_ids") or []
        if not isinstance(raw_remove, list):
            raise ValueError("درخواست نامعتبر است.")
        for rid in raw_remove:
            remove_ids.add(parse_int(rid, 1, 10 ** 9, "شناسهٔ قلم"))
        remove_ids &= {r["id"] for r in rows}

        kept_orphans = [r for r in rows if r["food_id"] is None and r["id"] not in remove_ids]

        # اقلام جدید (food_id → qty)
        items_in = data.get("items") or []
        if not isinstance(items_in, list):
            raise ValueError("اقلام سفارش نامعتبر است.")
        qty_map = {}
        for it in items_in:
            if not isinstance(it, dict):
                raise ValueError("اقلام سفارش نامعتبر است.")
            food_id = parse_int(it.get("food_id"), 1, 10 ** 9, "شناسهٔ غذا")
            qty = parse_int(it.get("qty"), 1, MAX_QTY, "تعداد")
            qty_map[food_id] = qty_map.get(food_id, 0) + qty
            if qty_map[food_id] > MAX_QTY:
                raise ValueError(f"حداکثر تعداد هر غذا {fa_num(MAX_QTY)} است.")

        if len(qty_map) + len(kept_orphans) == 0:
            raise ValueError("فاکتور باید حداقل یک قلم داشته باشد.")
        if len(qty_map) + len(kept_orphans) > MAX_ITEMS:
            raise ValueError(f"حداکثر {fa_num(MAX_ITEMS)} غذای متفاوت مجاز است.")

        subtotal = 0
        lines = []  # (food_id, name, unit_price, qty, line_total, existing_row|None)
        if qty_map:
            placeholders = ",".join("?" * len(qty_map))
            foods = db.execute(
                f"SELECT id, name, price, is_active FROM foods WHERE id IN ({placeholders})",
                list(qty_map),
            ).fetchall()
            food_map = {f["id"]: f for f in foods}
            for food_id, qty in qty_map.items():
                f = food_map.get(food_id)
                old = by_food.get(food_id)
                if f is None and old is None:
                    raise ValueError("یکی از غذاها یافت نشد.")
                if old is not None:
                    # قیمت اولیهٔ خط فاکتور حفظ می‌شود
                    unit, name = old["unit_price"], old["food_name"]
                else:
                    if not f["is_active"]:
                        raise ValueError(f"غذای «{f['name']}» فعال نیست و قابل افزودن نیست.")
                    unit, name = f["price"], f["name"]
                line_total = unit * qty
                subtotal += line_total
                lines.append((food_id, name, unit, qty, line_total, old))
        for r in kept_orphans:
            subtotal += r["line_total"]

        discount = parse_money(data.get("discount", 0) or 0, MAX_MONEY)
        if discount > subtotal:
            raise ValueError("تخفیف نمی‌تواند بیشتر از جمع سفارش باشد.")
        total = subtotal - discount

        raw_name = (data.get("customer_name") or "").strip()
        customer_name = check_name(raw_name) if raw_name else ""
        customer_id = None
        if customer_name:
            matches = db.execute(
                "SELECT id FROM customers WHERE skey = ?", (search_key(customer_name),)
            ).fetchall()
            if len(matches) == 1:
                customer_id = matches[0]["id"]

        # اعمال تغییرات
        kept_ids = set()
        for food_id, name, unit, qty, line_total, old in lines:
            if old is not None:
                db.execute(
                    "UPDATE order_items SET qty = ?, line_total = ? WHERE id = ?",
                    (qty, line_total, old["id"]),
                )
                kept_ids.add(old["id"])
            else:
                db.execute(
                    "INSERT INTO order_items (order_id, food_id, food_name, unit_price, qty, line_total)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (order["id"], food_id, name, unit, qty, line_total),
                )
        for r in rows:
            if r["id"] in kept_ids:
                continue
            if r["food_id"] is None:
                if r["id"] in remove_ids:
                    db.execute("DELETE FROM order_items WHERE id = ?", (r["id"],))
            else:
                db.execute("DELETE FROM order_items WHERE id = ?", (r["id"],))

        db.execute(
            "UPDATE orders SET subtotal = ?, discount = ?, total = ?,"
            " customer_id = ?, customer_name = ?, skey = ? WHERE id = ?",
            (subtotal, discount, total, customer_id, customer_name,
             search_key(customer_name), order["id"]),
        )
        db.execute("COMMIT")
    except ValueError as e:
        db.execute("ROLLBACK")
        return jsonify(ok=False, error=str(e)), 400
    except Exception:
        db.execute("ROLLBACK")
        raise

    return jsonify(ok=True, order_no=order_no,
                   invoice_url=url_for("main.invoice", order_no=order_no))


# --- تسویهٔ فاکتور ---------------------------------------------------------- #
@bp.post("/orders/<int:order_no>/settle")
def order_settle(order_no: int):
    """دریافت وجه، تسویه و ساخت فاکتور حسابداری در یک تراکنش."""
    db = get_db()
    nxt = safe_next(request.form.get("next"), url_for("main.invoice", order_no=order_no))
    json_data = request.get_json(silent=True) if request.is_json else {}
    if not isinstance(json_data, dict):
        json_data = {}
    db.execute("BEGIN IMMEDIATE")
    try:
        order = db.execute("SELECT * FROM orders WHERE order_no = ?", (order_no,)).fetchone()
        if order is None:
            abort(404)
        if order["settled_at"]:
            db.execute("ROLLBACK")
            message = "این فاکتور قبلاً تسویه شده است."
            if wants_json() or request.is_json:
                return jsonify(ok=False, error=message), 400
            flash(message, "err")
            return redirect(nxt)
        settle_orders_with_accounting(
            db, [order["id"]], utc_now_str(), _settlement_payment_method(json_data)
        )
        db.execute("COMMIT")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        if wants_json() or request.is_json:
            return jsonify(ok=False, error=str(exc)), 400
        flash(str(exc), "err")
        return redirect(nxt)
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise

    message = "مبلغ فاکتور دریافت، تسویه و به حسابداری منتقل شد."
    flash(message, "ok")
    if wants_json() or request.is_json:
        return jsonify(ok=True, order_no=order_no, message=message,
                       invoice_url=url_for("main.invoice", order_no=order_no))
    return redirect(nxt)


@bp.post("/orders/<int:order_no>/unsettle")
def order_unsettle(order_no: int):
    """فاکتور تسویه‌شده و فاکتور حسابداری مرتبط غیرقابل ویرایش‌اند."""
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE order_no = ?", (order_no,)).fetchone()
    if order is None:
        abort(404)
    nxt = safe_next(request.form.get("next"), url_for("main.invoice", order_no=order_no))
    if order["settled_at"]:
        flash("سفارش تسویه‌شده و فاکتور حسابداری آن غیرقابل ویرایش است.", "err")
    else:
        flash("این سفارش هنوز تسویه نشده است.", "err")
    return redirect(nxt)


# --- مشتریان --------------------------------------------------------------- #
@bp.route("/customers", methods=["GET", "POST"])
def customers_page():
    db = get_db()
    if request.method == "POST":
        nxt = safe_next(request.form.get("next"), url_for("main.customers_page"))
        try:
            name = check_name(request.form.get("name"))
            phone = check_phone(request.form.get("phone"))
            db.execute(
                "INSERT INTO customers (name, phone, skey, created_at) VALUES (?, ?, ?, ?)",
                (name, phone, search_key(name), utc_now_str()),
            )
            db.commit()
            flash("مشتری با موفقیت ثبت شد.", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(nxt)

    rows = db.execute("SELECT * FROM customers ORDER BY name").fetchall()
    return render_template("customers.html", rows=rows)


@bp.route("/customers/<int:cid>")
def customer_detail(cid: int):
    db = get_db()
    customer = db.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
    if customer is None:
        abort(404)
    orders = db.execute(
        "SELECT * FROM orders WHERE customer_id = ? ORDER BY id DESC LIMIT 100", (cid,)
    ).fetchall()
    return render_template("customer_detail.html", customer=customer, orders=orders)


@bp.post("/customers/<int:cid>/edit")
def customer_edit(cid: int):
    db = get_db()
    nxt = safe_next(request.form.get("next"), url_for("main.customers_page"))
    customer = db.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
    if customer is None:
        abort(404)
    try:
        name = check_name(request.form.get("name"))
        phone = check_phone(request.form.get("phone"))
        db.execute(
            "UPDATE customers SET name = ?, phone = ?, skey = ? WHERE id = ?",
            (name, phone, search_key(name), cid),
        )
        db.commit()
        flash("اطلاعات مشتری به‌روزرسانی شد.", "ok")
    except ValueError as e:
        flash(str(e), "err")
    return redirect(nxt)


@bp.post("/customers/<int:cid>/delete")
def customer_delete(cid: int):
    db = get_db()
    nxt = safe_next(request.form.get("next"), url_for("main.customers_page"))
    db.execute("DELETE FROM customers WHERE id = ?", (cid,))
    db.commit()
    flash("مشتری حذف شد. سوابق سفارش‌ها حفظ می‌شود.", "ok")
    return redirect(nxt)


# --- منو ------------------------------------------------------------------- #
@bp.route("/menu", methods=["GET", "POST"])
def menu_page():
    db = get_db()
    if request.method == "POST":
        nxt = safe_next(request.form.get("next"), url_for("main.menu_page"))
        try:
            name = check_name(request.form.get("name"))
            price = parse_money(request.form.get("price"))
            category = (request.form.get("category") or "").strip()[:CATEGORY_MAX]
            now = utc_now_str()
            db.execute(
                "INSERT INTO foods (name, price, category, is_active, sort_order, created_at, updated_at)"
                " VALUES (?, ?, ?, 1, (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM foods), ?, ?)",
                (name, price, category, now, now),
            )
            db.commit()
            flash("غذا به منو اضافه شد.", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(nxt)

    rows = db.execute("SELECT * FROM foods ORDER BY sort_order, id").fetchall()
    return render_template("menu.html", rows=rows)


@bp.post("/menu/<int:fid>/edit")
def menu_edit(fid: int):
    db = get_db()
    nxt = safe_next(request.form.get("next"), url_for("main.menu_page"))
    food = db.execute("SELECT * FROM foods WHERE id = ?", (fid,)).fetchone()
    if food is None:
        abort(404)
    try:
        name = check_name(request.form.get("name"))
        price = parse_money(request.form.get("price"))
        category = (request.form.get("category") or "").strip()[:CATEGORY_MAX]
        db.execute(
            "UPDATE foods SET name = ?, price = ?, category = ?, updated_at = ? WHERE id = ?",
            (name, price, category, utc_now_str(), fid),
        )
        db.commit()
        flash("غذا ویرایش شد.", "ok")
    except ValueError as e:
        flash(str(e), "err")
    return redirect(nxt)


@bp.post("/menu/<int:fid>/toggle")
def menu_toggle(fid: int):
    db = get_db()
    nxt = safe_next(request.form.get("next"), url_for("main.menu_page"))
    food = db.execute("SELECT * FROM foods WHERE id = ?", (fid,)).fetchone()
    if food is None:
        abort(404)
    new_state = 0 if food["is_active"] else 1
    db.execute("UPDATE foods SET is_active = ?, updated_at = ? WHERE id = ?", (new_state, utc_now_str(), fid))
    db.commit()
    flash("غذا فعال شد." if new_state else "غذا غیرفعال شد.", "ok")
    return redirect(nxt)


# --- گزارش روزانه ---------------------------------------------------------- #
@bp.route("/report")
def report():
    raw = (request.args.get("date") or "").strip()
    today_j = local_today_jalali()
    err = None
    d = today_j
    if raw:
        try:
            d = parse_jalali(raw)
        except ValueError:
            err = "تاریخ واردشده معتبر نیست. نمونهٔ درست: ۱۴۰۳/۰۹/۲۱"
            d = today_j

    g0 = d.togregorian()
    g1 = g0 + timedelta(days=1)
    tz = get_tz()
    start_utc = datetime(g0.year, g0.month, g0.day, tzinfo=tz).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    end_utc = datetime(g1.year, g1.month, g1.day, tzinfo=tz).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    db = get_db()
    agg = db.execute(
        "SELECT COUNT(*) AS c, COALESCE(SUM(total), 0) AS t, COALESCE(SUM(discount), 0) AS d"
        " FROM orders WHERE created_at >= ? AND created_at < ?",
        (start_utc, end_utc),
    ).fetchone()
    rows = db.execute(
        "SELECT * FROM orders WHERE created_at >= ? AND created_at < ? ORDER BY created_at",
        (start_utc, end_utc),
    ).fetchall()

    return render_template(
        "report.html",
        rows=rows, err=err,
        date_str=f"{fa_num(d.year)}/{fa_num(f'{d.month:02d}')}/{fa_num(f'{d.day:02d}')}",
        today_str=f"{fa_num(today_j.year)}/{fa_num(f'{today_j.month:02d}')}/{fa_num(f'{today_j.day:02d}')}",
        jdate_long=jalali_parts(ts_to_local(start_utc))["long"].split("،")[0],
        count=agg["c"], sales=agg["t"], discounts=agg["d"],
    )


# --- پشتیبان‌گیری ---------------------------------------------------------- #
@bp.route("/backup")
def backup():
    db_path = current_app.config["DB_PATH"]
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(tmp)
        with dst:
            src.backup(dst)  # API پشتیبان‌گیری SQLite — امن هنگام اجرای برنامه
        dst.close()
        src.close()
        data = Path(tmp).read_bytes()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    stamp = datetime.now(get_tz()).strftime("%Y%m%d-%H%M%S")
    return Response(
        data,
        mimetype="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename=khatoon-backup-{stamp}.db"},
    )


# --------------------------------------------------------------------------- #
#  صفحات خطا
# --------------------------------------------------------------------------- #
def _error_response(code: int, message: str):
    if request.path.startswith("/api/"):
        return jsonify(ok=False, error=message), code
    return render_template("error.html", code=code, message=message), code


# --------------------------------------------------------------------------- #
#  ساخت برنامه
# --------------------------------------------------------------------------- #
def create_app(db_path=None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("KHATOON_SECRET") or secrets.token_hex(16),
        MAX_CONTENT_LENGTH=MAX_CONTENT_LENGTH,
        JSON_AS_ASCII=False,
    )

    if db_path is None:
        path, warning = resolve_db_path()
        if warning:
            cli(warning, warning)
    else:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
    app.config["DB_PATH"] = str(path)

    with app.app_context():
        conn = sqlite3.connect(str(path))
        try:
            init_db(conn)
            init_accounting_db(conn)
            init_management_db(conn)
        finally:
            conn.close()

    # فیلترهای قالب
    env = app.jinja_env
    env.filters["money"] = money
    env.filters["fa"] = fa_num

    def f_jdate(ts):
        dt = ts_to_local(ts)
        return jalali_parts(dt)["date"] if dt else ""

    def f_jtime(ts):
        dt = ts_to_local(ts)
        return jalali_parts(dt)["time"] if dt else ""

    def f_jlong(ts):
        dt = ts_to_local(ts)
        return jalali_parts(dt)["long"] if dt else ""

    env.filters["jdate"] = f_jdate
    env.filters["jtime"] = f_jtime
    env.filters["jlong"] = f_jlong
    env.globals["RESTAURANT_NAME"] = RESTAURANT_NAME
    env.globals["current_today_label"] = current_today_label

    app.register_blueprint(bp)
    app.register_blueprint(accounting_bp)
    app.register_blueprint(management_bp)
    try:
        app.json.ensure_ascii = False
    except Exception:
        pass

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.after_request
    def no_store(resp):
        if resp.mimetype in ("text/html", "application/json"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(400)
    def bad_request(e):
        return _error_response(400, "درخواست نامعتبر است.")

    @app.errorhandler(404)
    def not_found(_e):
        return _error_response(404, "صفحه یا مورد موردنظر یافت نشد.")

    @app.errorhandler(413)
    def too_large(_e):
        return _error_response(413, "حجم درخواست بیش از حد مجاز است.")

    @app.errorhandler(500)
    def server_error(_e):
        return _error_response(500, "خطای داخلی سرور رخ داد. دوباره تلاش کنید.")

    return app


def main() -> None:
    host = os.environ.get("KHATOON_HOST", "127.0.0.1")
    port = int(os.environ.get("KHATOON_PORT", "5000"))
    debug = os.environ.get("KHATOON_DEBUG", "").strip().lower() in ("1", "true", "yes", "on")
    cli(f"سامانهٔ {APP_NAME} آماده است → http://127.0.0.1:{port}",
        f"{APP_NAME} is ready → http://127.0.0.1:{port}")
    create_app().run(host=host, port=port, debug=debug)


if __name__ == "__main__":
    main()
