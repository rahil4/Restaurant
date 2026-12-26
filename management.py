#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ماژول مدیریت کاربران، پرسنل، حضور و حقوق رستوران خاتون.

این blueprint از همان اتصال SQLite و تم حسابداری استفاده می‌کند. پرداخت
حقوق در همان تراکنش، یک هزینهٔ «حقوق پرسنل» در حسابداری ایجاد می‌کند.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime

import jdatetime
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from accounting import (
    EXPENSE_CATEGORIES,
    EXPENSE_PAYMENT_METHODS,
    J_MONTHS_FA,
    MAX_MONEY,
    current_today_label,
    fa_num,
    get_db,
    insert_expense_record,
    local_now,
    local_timestamp,
    month_bounds,
    to_ascii_digits,
    utc_now_str,
)


bp = Blueprint("management", __name__, url_prefix="/management")

USER_ROLES = ("مدیر", "کاربر صندوق", "حسابدار", "پرسنل")
ATTENDANCE_STATUSES = ("حاضر", "غایب", "مرخصی", "دیرکرد")
PHONE_RE = re.compile(r"^\+?[0-9]{8,15}$")
USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,40}$")
TIME_RE = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")

PAGE_META = {
    "dashboard": ("مدیریت رستوران", "کاربران، پرسنل، حضور و امور مالی در یک نگاه"),
    "users": ("کاربران برنامه", "ثبت حساب کاربری و تعیین نقش کاربران صندوق و حسابداری"),
    "staff": ("پرسنل", "پروندهٔ پرسنل، نقش شغلی و حقوق پایه"),
    "attendance": ("حضور و غیاب", "ثبت روزانهٔ حضور، غیاب، مرخصی و دیرکرد"),
    "payroll": ("پرداخت حقوق", "پرداخت ماهانهٔ حقوق و ثبت خودکار هزینه در حسابداری"),
    "finance": ("امور مالی", "هزینه‌ها، حقوق پرسنل و خلاصهٔ مالی مدیریت"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS management_users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name     TEXT NOT NULL CHECK (length(full_name) BETWEEN 2 AND 80),
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('مدیر', 'کاربر صندوق', 'حسابدار', 'پرسنل')),
    phone         TEXT NOT NULL DEFAULT '',
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS staff_members (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name   TEXT NOT NULL CHECK (length(full_name) BETWEEN 2 AND 80),
    phone       TEXT NOT NULL DEFAULT '',
    position    TEXT NOT NULL DEFAULT 'پرسنل' CHECK (length(position) BETWEEN 2 AND 80),
    user_id     INTEGER UNIQUE REFERENCES management_users(id) ON DELETE SET NULL,
    base_salary INTEGER NOT NULL DEFAULT 0 CHECK (base_salary >= 0 AND base_salary <= 1000000000000000),
    hire_date   TEXT NOT NULL DEFAULT '',
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attendance_records (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_id   INTEGER NOT NULL REFERENCES staff_members(id) ON DELETE CASCADE,
    work_date  TEXT NOT NULL,
    status     TEXT NOT NULL CHECK (status IN ('حاضر', 'غایب', 'مرخصی', 'دیرکرد')),
    check_in   TEXT NOT NULL DEFAULT '',
    check_out  TEXT NOT NULL DEFAULT '',
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (staff_id, work_date)
);
CREATE TABLE IF NOT EXISTS salary_payments (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_id             INTEGER NOT NULL REFERENCES staff_members(id) ON DELETE CASCADE,
    period_year          INTEGER NOT NULL CHECK (period_year BETWEEN 1178 AND 1500),
    period_month         INTEGER NOT NULL CHECK (period_month BETWEEN 1 AND 12),
    amount               INTEGER NOT NULL CHECK (amount > 0 AND amount <= 1000000000000000),
    payment_method       TEXT NOT NULL,
    paid_at              TEXT NOT NULL,
    note                 TEXT NOT NULL DEFAULT '',
    accounting_expense_id INTEGER UNIQUE REFERENCES accounting_expenses(id) ON DELETE SET NULL,
    created_at           TEXT NOT NULL,
    UNIQUE (staff_id, period_year, period_month)
);
CREATE INDEX IF NOT EXISTS idx_mgmt_users_role ON management_users(role, is_active);
CREATE INDEX IF NOT EXISTS idx_mgmt_staff_active ON staff_members(is_active, full_name);
CREATE INDEX IF NOT EXISTS idx_mgmt_attendance_date ON attendance_records(work_date, status);
CREATE INDEX IF NOT EXISTS idx_mgmt_salary_period ON salary_payments(period_year, period_month);
"""


def init_management_db(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.commit()


def parse_int(value, label="مقدار", lo=1, hi=10 ** 9):
    s = to_ascii_digits(str(value if value is not None else "")).strip()
    s = re.sub(r"[٬,\s]", "", s)
    if not re.fullmatch(r"\d+", s):
        raise ValueError(f"{label} نامعتبر است.")
    number = int(s)
    if not lo <= number <= hi:
        raise ValueError(f"{label} باید بین {fa_num(lo)} تا {fa_num(hi)} باشد.")
    return number


def parse_money(value, label="مبلغ", allow_zero=True):
    number = parse_int(value, label, 0 if allow_zero else 1, MAX_MONEY)
    return number


def check_name(value, label="نام"):
    value = str(value or "").strip()
    if not 2 <= len(value) <= 80:
        raise ValueError(f"{label} باید بین ۲ تا ۸۰ نویسه باشد.")
    return value


def check_phone(value):
    value = to_ascii_digits(str(value or "").strip())
    if value and not PHONE_RE.fullmatch(value):
        raise ValueError("شمارهٔ تلفن نامعتبر است.")
    return value


def check_username(value):
    value = to_ascii_digits(str(value or "").strip()).lower()
    if not USERNAME_RE.fullmatch(value):
        raise ValueError("نام کاربری باید ۳ تا ۴۰ نویسهٔ انگلیسی، عدد، نقطه یا underscore باشد.")
    return value


def check_password(value):
    value = str(value or "")
    if not 8 <= len(value) <= 128:
        raise ValueError("رمز عبور باید بین ۸ تا ۱۲۸ نویسه باشد.")
    return value


def normalize_jalali_date(value, label="تاریخ", allow_blank=False):
    s = to_ascii_digits(str(value or "")).strip().replace("-", "/").replace(".", "/")
    if not s and allow_blank:
        return ""
    match = re.fullmatch(r"(\d{3,4})/(\d{1,2})/(\d{1,2})", s)
    if not match:
        raise ValueError(f"{label} معتبر نیست. نمونه: ۱۴۰۵/۱۰/۰۵")
    try:
        date = jdatetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except Exception:
        raise ValueError(f"{label} معتبر نیست. نمونه: ۱۴۰۵/۱۰/۰۵")
    return f"{date.year:04d}/{date.month:02d}/{date.day:02d}"


def today_jalali_string():
    date = jdatetime.date.fromgregorian(date=local_now().date())
    return f"{date.year:04d}/{date.month:02d}/{date.day:02d}"


def current_jalali_period():
    date = jdatetime.date.fromgregorian(date=local_now().date())
    return date.year, date.month


def check_time(value, label):
    value = to_ascii_digits(str(value or "")).strip()
    if value and not TIME_RE.fullmatch(value):
        raise ValueError(f"{label} معتبر نیست. نمونه: ۰۹:۳۰")
    return value


def safe_next(default):
    target = request.form.get("next") or request.args.get("next")
    if target and target.startswith("/management") and not target.startswith("//"):
        return target
    return default


def render_page(template, page, **context):
    context.setdefault("q", request.args.get("q", ""))
    return render_template(
        f"management/{template}.html", page=page, page_meta=PAGE_META[page],
        section="management", today_label=current_today_label(), menu_items=[], **context,
    )


def _staff_or_404(db, staff_id):
    row = db.execute("SELECT * FROM staff_members WHERE id = ?", (staff_id,)).fetchone()
    if row is None:
        abort(404)
    return row


def _user_or_404(db, user_id):
    row = db.execute("SELECT * FROM management_users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        abort(404)
    return row


def _validate_user_link(db, raw_user_id):
    if raw_user_id in (None, "", 0, "0"):
        return None
    user_id = parse_int(raw_user_id, "شناسهٔ کاربر")
    if not db.execute("SELECT 1 FROM management_users WHERE id = ?", (user_id,)).fetchone():
        raise ValueError("کاربر انتخاب‌شده یافت نشد.")
    return user_id


# --------------------------------------------------------------------------- #
#  داشبورد و صفحات
# --------------------------------------------------------------------------- #
@bp.route("")
@bp.route("/")
@bp.route("/dashboard")
def dashboard():
    db = get_db()
    year, month = current_jalali_period()
    month_start, month_end = month_bounds(year, month)
    today = today_jalali_string()
    data = {
        "active_users": db.execute("SELECT COUNT(*) FROM management_users WHERE is_active = 1").fetchone()[0],
        "active_staff": db.execute("SELECT COUNT(*) FROM staff_members WHERE is_active = 1").fetchone()[0],
        "present_today": db.execute(
            "SELECT COUNT(*) FROM attendance_records WHERE work_date = ? AND status IN ('حاضر', 'دیرکرد')",
            (today,),
        ).fetchone()[0],
        "absent_today": db.execute(
            "SELECT COUNT(*) FROM attendance_records WHERE work_date = ? AND status = 'غایب'", (today,)
        ).fetchone()[0],
        "salary_month": db.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM salary_payments WHERE period_year = ? AND period_month = ?",
            (year, month),
        ).fetchone()[0],
        "expenses_month": db.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM accounting_expenses WHERE created_at >= ? AND created_at < ?",
            (month_start, month_end),
        ).fetchone()[0],
        "pos_invoices": db.execute(
            "SELECT COUNT(*) FROM accounting_invoices WHERE source_type = 'pos_order'"
        ).fetchone()[0],
        "pos_sales": db.execute(
            "SELECT COALESCE(SUM(total), 0) FROM accounting_invoices WHERE source_type = 'pos_order'"
        ).fetchone()[0],
    }
    recent_staff = db.execute(
        "SELECT * FROM staff_members ORDER BY id DESC LIMIT 5"
    ).fetchall()
    recent_payments = db.execute(
        """SELECT p.*, s.full_name AS staff_name FROM salary_payments p
        JOIN staff_members s ON s.id = p.staff_id
        ORDER BY p.id DESC LIMIT 5"""
    ).fetchall()
    return render_page(
        "dashboard", "dashboard", data=data, today=today,
        recent_staff=recent_staff, recent_payments=recent_payments,
    )


@bp.route("/users")
def users():
    db = get_db()
    rows = db.execute(
        """SELECT u.*, (SELECT COUNT(*) FROM staff_members s WHERE s.user_id = u.id) AS staff_count
        FROM management_users u ORDER BY u.id DESC"""
    ).fetchall()
    return render_page("users", "users", rows=rows, roles=USER_ROLES)


@bp.post("/users/new")
def create_user():
    db = get_db()
    try:
        full_name = check_name(request.form.get("full_name"), "نام و نام خانوادگی")
        username = check_username(request.form.get("username"))
        password = check_password(request.form.get("password"))
        role = str(request.form.get("role") or "").strip()
        if role not in USER_ROLES:
            raise ValueError("نقش کاربر نامعتبر است.")
        phone = check_phone(request.form.get("phone"))
        now = utc_now_str()
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO management_users
            (full_name, username, password_hash, role, phone, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)""",
            (full_name, username, generate_password_hash(password), role, phone, now, now),
        )
        db.execute("COMMIT")
        flash("کاربر برنامه با موفقیت ثبت شد.", "ok")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    except sqlite3.IntegrityError:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash("این نام کاربری قبلاً ثبت شده است.", "err")
    return redirect(safe_next(url_for("management.users")))


@bp.post("/users/<int:user_id>/edit")
def edit_user(user_id):
    db = get_db()
    _user_or_404(db, user_id)
    try:
        full_name = check_name(request.form.get("full_name"), "نام و نام خانوادگی")
        role = str(request.form.get("role") or "").strip()
        if role not in USER_ROLES:
            raise ValueError("نقش کاربر نامعتبر است.")
        phone = check_phone(request.form.get("phone"))
        is_active = 1 if request.form.get("is_active") == "1" else 0
        if is_active == 0:
            manager = db.execute(
                "SELECT role, is_active FROM management_users WHERE id = ?", (user_id,)
            ).fetchone()
            if manager["role"] == "مدیر" and manager["is_active"]:
                active_managers = db.execute(
                    "SELECT COUNT(*) FROM management_users WHERE role = 'مدیر' AND is_active = 1"
                ).fetchone()[0]
                if active_managers <= 1:
                    raise ValueError("نمی‌توانید تنها مدیر فعال برنامه را غیرفعال کنید.")
        password = request.form.get("password") or ""
        password_hash = None
        if password:
            password_hash = generate_password_hash(check_password(password))
        db.execute("BEGIN IMMEDIATE")
        if password_hash:
            db.execute(
                """UPDATE management_users SET full_name = ?, role = ?, phone = ?, is_active = ?,
                password_hash = ?, updated_at = ? WHERE id = ?""",
                (full_name, role, phone, is_active, password_hash, utc_now_str(), user_id),
            )
        else:
            db.execute(
                """UPDATE management_users SET full_name = ?, role = ?, phone = ?, is_active = ?,
                updated_at = ? WHERE id = ?""",
                (full_name, role, phone, is_active, utc_now_str(), user_id),
            )
        db.execute("COMMIT")
        flash("اطلاعات کاربر به‌روزرسانی شد.", "ok")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    return redirect(safe_next(url_for("management.users")))


@bp.post("/users/<int:user_id>/toggle")
def toggle_user(user_id):
    db = get_db()
    user = _user_or_404(db, user_id)
    new_state = 0 if user["is_active"] else 1
    if new_state == 0 and user["role"] == "مدیر":
        active_managers = db.execute(
            "SELECT COUNT(*) FROM management_users WHERE role = 'مدیر' AND is_active = 1"
        ).fetchone()[0]
        if active_managers <= 1:
            flash("نمی‌توانید تنها مدیر فعال برنامه را غیرفعال کنید.", "err")
            return redirect(safe_next(url_for("management.users")))
    db.execute("UPDATE management_users SET is_active = ?, updated_at = ? WHERE id = ?",
               (new_state, utc_now_str(), user_id))
    db.commit()
    flash("وضعیت کاربر به‌روزرسانی شد.", "ok")
    return redirect(safe_next(url_for("management.users")))


@bp.route("/staff")
def staff():
    db = get_db()
    rows = db.execute(
        """SELECT s.*, u.username, u.full_name AS user_name FROM staff_members s
        LEFT JOIN management_users u ON u.id = s.user_id ORDER BY s.id DESC"""
    ).fetchall()
    users_rows = db.execute(
        "SELECT id, full_name, username, role FROM management_users WHERE is_active = 1 ORDER BY full_name"
    ).fetchall()
    return render_page("staff", "staff", rows=rows, users=users_rows,
                       today=today_jalali_string())


@bp.post("/staff/new")
def create_staff():
    db = get_db()
    try:
        full_name = check_name(request.form.get("full_name"), "نام پرسنل")
        phone = check_phone(request.form.get("phone"))
        position = check_name(request.form.get("position") or "پرسنل", "سمت شغلی")
        user_id = _validate_user_link(db, request.form.get("user_id"))
        base_salary = parse_money(request.form.get("base_salary") or 0, "حقوق پایه")
        hire_date = normalize_jalali_date(request.form.get("hire_date"), allow_blank=True)
        now = utc_now_str()
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO staff_members
            (full_name, phone, position, user_id, base_salary, hire_date, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)""",
            (full_name, phone, position, user_id, base_salary, hire_date, now, now),
        )
        db.execute("COMMIT")
        flash("پرسنل جدید ثبت شد.", "ok")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    except sqlite3.IntegrityError:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash("این کاربر قبلاً به یک پروندهٔ پرسنلی متصل شده است.", "err")
    return redirect(safe_next(url_for("management.staff")))


@bp.post("/staff/<int:staff_id>/edit")
def edit_staff(staff_id):
    db = get_db()
    _staff_or_404(db, staff_id)
    try:
        full_name = check_name(request.form.get("full_name"), "نام پرسنل")
        phone = check_phone(request.form.get("phone"))
        position = check_name(request.form.get("position") or "پرسنل", "سمت شغلی")
        user_id = _validate_user_link(db, request.form.get("user_id"))
        base_salary = parse_money(request.form.get("base_salary") or 0, "حقوق پایه")
        hire_date = normalize_jalali_date(request.form.get("hire_date"), allow_blank=True)
        is_active = 1 if request.form.get("is_active") == "1" else 0
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """UPDATE staff_members SET full_name = ?, phone = ?, position = ?, user_id = ?,
            base_salary = ?, hire_date = ?, is_active = ?, updated_at = ? WHERE id = ?""",
            (full_name, phone, position, user_id, base_salary, hire_date, is_active,
             utc_now_str(), staff_id),
        )
        db.execute("COMMIT")
        flash("اطلاعات پرسنل به‌روزرسانی شد.", "ok")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    except sqlite3.IntegrityError:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash("این کاربر قبلاً به پرسنل دیگری متصل شده است.", "err")
    return redirect(safe_next(url_for("management.staff")))


@bp.post("/staff/<int:staff_id>/toggle")
def toggle_staff(staff_id):
    db = get_db()
    row = _staff_or_404(db, staff_id)
    new_state = 0 if row["is_active"] else 1
    db.execute("UPDATE staff_members SET is_active = ?, updated_at = ? WHERE id = ?",
               (new_state, utc_now_str(), staff_id))
    db.commit()
    flash("وضعیت پرسنل به‌روزرسانی شد.", "ok")
    return redirect(safe_next(url_for("management.staff")))


# --------------------------------------------------------------------------- #
#  حضور و غیاب
# --------------------------------------------------------------------------- #
@bp.route("/attendance")
def attendance():
    db = get_db()
    selected = request.args.get("date", "").strip() or today_jalali_string()
    error = None
    try:
        selected = normalize_jalali_date(selected, "تاریخ حضور")
    except ValueError as exc:
        error = str(exc)
        selected = today_jalali_string()
    staff_rows = db.execute(
        "SELECT id, full_name, position, is_active FROM staff_members ORDER BY full_name"
    ).fetchall()
    rows = db.execute(
        """SELECT a.*, s.full_name AS staff_name, s.position FROM attendance_records a
        JOIN staff_members s ON s.id = a.staff_id WHERE a.work_date = ? ORDER BY s.full_name""",
        (selected,),
    ).fetchall()
    counts = {status: 0 for status in ATTENDANCE_STATUSES}
    for row in rows:
        counts[row["status"]] += 1
    return render_page(
        "attendance", "attendance", rows=rows, staff_rows=staff_rows,
        selected_date=selected, counts=counts, statuses=ATTENDANCE_STATUSES, error=error,
        today=today_jalali_string(),
    )


@bp.post("/attendance/save")
def save_attendance():
    db = get_db()
    try:
        staff_id = parse_int(request.form.get("staff_id"), "شناسهٔ پرسنل")
        _staff_or_404(db, staff_id)
        work_date = normalize_jalali_date(request.form.get("date"), "تاریخ حضور")
        status = str(request.form.get("status") or "").strip()
        if status not in ATTENDANCE_STATUSES:
            raise ValueError("وضعیت حضور نامعتبر است.")
        check_in = check_time(request.form.get("check_in"), "ساعت ورود")
        check_out = check_time(request.form.get("check_out"), "ساعت خروج")
        if status in ("غایب", "مرخصی"):
            check_in = check_out = ""
        note = str(request.form.get("note") or "").strip()[:500]
        now = utc_now_str()
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO attendance_records
            (staff_id, work_date, status, check_in, check_out, note, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(staff_id, work_date) DO UPDATE SET
              status = excluded.status, check_in = excluded.check_in,
              check_out = excluded.check_out, note = excluded.note, updated_at = excluded.updated_at""",
            (staff_id, work_date, status, check_in, check_out, note, now, now),
        )
        db.execute("COMMIT")
        flash("حضور و غیاب ثبت و به‌روزرسانی شد.", "ok")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    return redirect(safe_next(url_for("management.attendance", date=request.form.get("date") or today_jalali_string())))


# --------------------------------------------------------------------------- #
#  حقوق و امور مالی
# --------------------------------------------------------------------------- #
@bp.route("/payroll")
def payroll():
    db = get_db()
    year, month = current_jalali_period()
    rows = db.execute(
        """SELECT p.*, s.full_name AS staff_name, s.position, e.title AS expense_title
        FROM salary_payments p JOIN staff_members s ON s.id = p.staff_id
        LEFT JOIN accounting_expenses e ON e.id = p.accounting_expense_id
        ORDER BY p.period_year DESC, p.period_month DESC, p.id DESC"""
    ).fetchall()
    staff_rows = db.execute(
        "SELECT id, full_name, position, base_salary, is_active FROM staff_members ORDER BY full_name"
    ).fetchall()
    return render_page(
        "payroll", "payroll", rows=rows, staff_rows=staff_rows,
        year=year, month=month, months=J_MONTHS_FA,
        payment_methods=EXPENSE_PAYMENT_METHODS,
    )


@bp.post("/payroll/pay")
def pay_salary():
    db = get_db()
    try:
        staff_id = parse_int(request.form.get("staff_id"), "شناسهٔ پرسنل")
        person = _staff_or_404(db, staff_id)
        year = parse_int(request.form.get("period_year"), "سال حقوق", 1178, 1500)
        month = parse_int(request.form.get("period_month"), "ماه حقوق", 1, 12)
        raw_amount = request.form.get("amount")
        amount = parse_money(raw_amount if raw_amount not in (None, "") else person["base_salary"],
                             "مبلغ حقوق", allow_zero=False)
        payment_method = str(request.form.get("payment_method") or "نقد").strip()
        if payment_method not in EXPENSE_PAYMENT_METHODS:
            raise ValueError("روش پرداخت حقوق نامعتبر است.")
        note = str(request.form.get("note") or "").strip()[:500]
        exists = db.execute(
            "SELECT 1 FROM salary_payments WHERE staff_id = ? AND period_year = ? AND period_month = ?",
            (staff_id, year, month),
        ).fetchone()
        if exists:
            raise ValueError("حقوق این ماه برای این پرسنل قبلاً پرداخت ثبت شده است.")
        paid_at = utc_now_str()
        title = f"حقوق {person['full_name']} — {J_MONTHS_FA[month - 1]} {fa_num(year)}"
        db.execute("BEGIN IMMEDIATE")
        # دوباره داخل تراکنش بررسی می‌کنیم تا درخواست هم‌زمان تکرار نشود.
        if db.execute(
            "SELECT 1 FROM salary_payments WHERE staff_id = ? AND period_year = ? AND period_month = ?",
            (staff_id, year, month),
        ).fetchone():
            raise ValueError("حقوق این ماه قبلاً ثبت شده است.")
        expense_id = insert_expense_record(
            db, title, "حقوق پرسنل", amount, payment_method,
            note or f"پرداخت حقوق {person['full_name']}", paid_at,
        )
        db.execute(
            """INSERT INTO salary_payments
            (staff_id, period_year, period_month, amount, payment_method, paid_at, note,
             accounting_expense_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (staff_id, year, month, amount, payment_method, paid_at, note, expense_id, paid_at),
        )
        db.execute("COMMIT")
        flash("حقوق پرداخت و هزینهٔ مربوطه در حسابداری ثبت شد.", "ok")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    except sqlite3.IntegrityError:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash("پرداخت حقوق تکراری یا نامعتبر است.", "err")
    return redirect(safe_next(url_for("management.payroll")))


@bp.route("/finance")
def finance():
    db = get_db()
    year, month = current_jalali_period()
    start, end = month_bounds(year, month)
    rows = db.execute(
        """SELECT e.*, p.id AS salary_payment_id, s.full_name AS staff_name
        FROM accounting_expenses e
        LEFT JOIN salary_payments p ON p.accounting_expense_id = e.id
        LEFT JOIN staff_members s ON s.id = p.staff_id
        ORDER BY e.created_at DESC, e.id DESC"""
    ).fetchall()
    month_expenses = db.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM accounting_expenses WHERE created_at >= ? AND created_at < ?",
        (start, end),
    ).fetchone()[0]
    salary_expenses = db.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM accounting_expenses WHERE category = 'حقوق پرسنل'"
    ).fetchone()[0]
    return render_page(
        "finance", "finance", rows=rows, month_expenses=month_expenses,
        salary_expenses=salary_expenses, categories=EXPENSE_CATEGORIES,
        payment_methods=EXPENSE_PAYMENT_METHODS, year=year, month=month,
        today=today_jalali_string(),
    )


@bp.post("/finance/expense")
def create_finance_expense():
    db = get_db()
    try:
        title = str(request.form.get("title") or "").strip()
        category = str(request.form.get("category") or "").strip()
        amount = parse_money(request.form.get("amount"), "مبلغ هزینه", allow_zero=False)
        payment_method = str(request.form.get("payment_method") or "نقد").strip()
        note = str(request.form.get("note") or "").strip()[:500]
        raw_date = request.form.get("date") or ""
        created_at = utc_now_str()
        if raw_date:
            date = normalize_jalali_date(raw_date, "تاریخ هزینه")
            parts = [int(value) for value in date.split("/")]
            greg = jdatetime.date(*parts).togregorian()
            created_at = local_timestamp(greg, 12, 0)
        db.execute("BEGIN IMMEDIATE")
        insert_expense_record(db, title, category, amount, payment_method, note, created_at)
        db.execute("COMMIT")
        flash("هزینهٔ مدیریت در حسابداری ثبت شد.", "ok")
    except ValueError as exc:
        if db.in_transaction:
            db.execute("ROLLBACK")
        flash(str(exc), "err")
    return redirect(safe_next(url_for("management.finance")))


@bp.get("/api/state")
def api_state():
    """دادهٔ غیرحساس مدیریت برای یکپارچه‌سازی؛ رمز عبور هرگز برنمی‌گردد."""
    db = get_db()
    users_rows = db.execute(
        "SELECT id, full_name, username, role, phone, is_active, created_at FROM management_users ORDER BY id"
    ).fetchall()
    staff_rows = db.execute("SELECT * FROM staff_members ORDER BY id").fetchall()
    attendance_rows = db.execute("SELECT * FROM attendance_records ORDER BY work_date DESC, id DESC").fetchall()
    payments_rows = db.execute("SELECT * FROM salary_payments ORDER BY id DESC").fetchall()
    return jsonify(
        ok=True, users=[dict(row) for row in users_rows],
        staff=[dict(row) for row in staff_rows],
        attendance=[dict(row) for row in attendance_rows],
        salary_payments=[dict(row) for row in payments_rows],
    )
