#!/usr/bin/env bash
# =====================================================================
#  راه‌انداز سامانهٔ مدیریت سفارش رستوران خاتون
#  سازگار با Termux اندروید و اوبونتو/WSL
#  اجرا:  bash start-termux.sh        (فارسی)
#         bash start-termux.sh en     (English messages)
# =====================================================================
set -u
cd "$(dirname "$0")"

MODE=fa
if [ "${1:-}" = "en" ] || [ "${KHATOON_LANG:-fa}" = "en" ]; then MODE=en; fi
say()   { if [ "$MODE" = en ]; then echo "$2"; else echo "$1"; fi; }
warn()  { if [ "$MODE" = en ]; then echo "$2" >&2; else echo "$1" >&2; fi; }
fail()  { warn "$1" "$2"; exit 1; }

# ---------- ۱) پایتون ۳.۹+ ----------
PY=""
PYVER=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    v=$("$cand" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null) || continue
    major=${v%%.*}; minor=${v#*.}
    if [ "$major" -gt 3 ] || { [ "$major" -eq 3 ] && [ "$minor" -ge 9 ]; }; then
      PY="$cand"; PYVER="$v"; break
    fi
  fi
done
[ -n "$PY" ] || fail \
  "پایتون ۳.۹ یا جدیدتر پیدا نشد. ابتدا نصب کنید: pkg install python  (Termux) یا sudo apt install python3 (اوبونتو)" \
  "Python 3.9+ not found. Install it first: pkg install python (Termux) or sudo apt install python3 (Ubuntu)."
say "پایتون $PYVER پیدا شد." "Found Python $PYVER."

# ---------- ۲) محیط مجازی ----------
VENV=".venv"
WITHOUT_PIP=0
if [ ! -x "$VENV/bin/python" ]; then
  say "در حال ساخت محیط مجازی..." "Creating virtual environment..."
  if ! "$PY" -m venv "$VENV" >/dev/null 2>&1; then
    # برخی نصب‌ها python3-venv/ensurepip ندارند
    "$PY" -m venv --without-pip "$VENV" >/dev/null 2>&1 || fail \
      "ساخت محیط مجازی ممکن نشد. در اوبونتو: sudo apt install python3-venv" \
      "Could not create virtual environment. On Ubuntu run: sudo apt install python3-venv"
    WITHOUT_PIP=1
    say "محیط مجازی بدون pip ساخته شد؛ وابستگی‌ها با pip سیستم نصب می‌شوند." \
        "Venv created without pip; dependencies will be installed with system pip."
  fi
fi
VPY="$VENV/bin/python"
[ -x "$VPY" ] || fail "فایل اجرایی محیط مجازی یافت نشد." "Venv python not found."

# ---------- ۳) وابستگی‌ها (فقط اگر نصب نباشند) ----------
if ! "$VPY" -c "import flask, jdatetime" >/dev/null 2>&1; then
  say "در حال نصب وابستگی‌ها (Flask و jdatetime)..." "Installing dependencies (Flask, jdatetime)..."
  OK=0
  if [ "$WITHOUT_PIP" -eq 0 ]; then
    if "$VPY" -m pip install --upgrade pip >/dev/null 2>&1 \
       && "$VPY" -m pip install -r requirements.txt >/dev/null 2>&1; then
      OK=1
    fi
  fi
  if [ "$OK" -ne 1 ]; then
    # خطای externally-managed-environment یا نبود pip → نصب در site-packages محیط مجازی
    TARGET=$("$VPY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])' 2>/dev/null)
    if [ -n "$TARGET" ] && "$PY" -m pip install --target "$TARGET" -r requirements.txt >/dev/null 2>&1; then
      OK=1
    fi
  fi
  [ "$OK" -eq 1 ] || fail \
    "نصب وابستگی‌ها شکست خورد. اینترنت را بررسی کنید یا دستی اجرا کنید: pip install -r requirements.txt" \
    "Dependency install failed. Check internet or run manually: pip install -r requirements.txt"
  say "وابستگی‌ها نصب شدند." "Dependencies installed."
else
  say "وابستگی‌ها از قبل نصب‌اند." "Dependencies already installed."
fi

# ---------- ۴) بررسی قابل‌نوشتن بودن پوشه ----------
if ! ( : > ".khatoon-write-test" ) 2>/dev/null; then
  warn "هشدار: پوشهٔ برنامه قابل نوشتن نیست؛ داده‌ها در ~/.local/share/khatoon ذخیره می‌شوند." \
       "WARNING: app folder is not writable; data will be stored in ~/.local/share/khatoon"
else
  rm -f ".khatoon-write-test"
fi

# ---------- ۵) پورت ----------
PORT="${KHATOON_PORT:-5000}"
tries=0
while [ "$tries" -lt 20 ]; do
  if "$VPY" - "$PORT" <<'EOF' >/dev/null 2>&1
import socket, sys
s = socket.socket()
s.bind(("127.0.0.1", int(sys.argv[1])))
s.close()
EOF
  then
    break
  fi
  PORT=$((PORT + 1))
  tries=$((tries + 1))
done
if [ "$tries" -ge 20 ]; then
  fail "پورت آزاد پیدا نشد. پورت دیگری تعیین کنید: KHATOON_PORT=5050 bash start-termux.sh" \
       "No free port found. Choose another: KHATOON_PORT=5050 bash start-termux.sh"
fi
if [ "$PORT" != "${KHATOON_PORT:-5000}" ]; then
  warn "پورت مشغول بود؛ از پورت $PORT استفاده می‌شود." "Port busy; using port $PORT."
fi

# ---------- ۶) اجرا ----------
export KHATOON_PORT="$PORT"
say "سامانهٔ خاتون آماده است." "Khatoon is ready."
say "در مرورگر باز کنید: http://127.0.0.1:$PORT" "Open in browser: http://127.0.0.1:$PORT"
say "برای توقف: Ctrl+C" "Stop with Ctrl+C"
exec "$VPY" app.py
