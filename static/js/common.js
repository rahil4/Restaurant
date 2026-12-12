/* common.js — ابزارهای مشترک رابط کاربری (فارسی/RTL) */
(function () {
  'use strict';

  /* ---------- ارقام و مبالغ ---------- */
  var PERSIAN_DIGITS = '۰۱۲۳۴۵۶۷۸۹';

  function toFaDigits(value) {
    return String(value).replace(/[0-9]/g, function (d) { return PERSIAN_DIGITS[+d]; });
  }

  function toEnDigits(value) {
    return String(value)
      .replace(/[۰-۹]/g, function (d) { return String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)); })
      .replace(/[٠-٩]/g, function (d) { return String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)); });
  }

  function formatMoney(n) {
    n = Math.trunc(Number(n) || 0);
    var s = String(Math.abs(n)).replace(/\B(?=(\d{3})+(?!\d))/g, '٬');
    return (n < 0 ? '-' : '') + toFaDigits(s);
  }

  function parseFaInt(value, fallback) {
    var s = toEnDigits(String(value == null ? '' : value)).replace(/[٬,\s]/g, '');
    if (!/^\d+$/.test(s)) return fallback;
    return parseInt(s, 10);
  }

  /* ---------- توکن یکتای فرم (ضد ثبت تکراری) ---------- */
  function genToken() {
    var chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-';
    var out = '';
    if (window.crypto && window.crypto.getRandomValues) {
      var buf = new Uint8Array(24);
      window.crypto.getRandomValues(buf);
      for (var i = 0; i < buf.length; i++) out += chars[buf[i] % chars.length];
    } else {
      for (var j = 0; j < 24; j++) out += chars[Math.floor(Math.random() * chars.length)];
    }
    return out;
  }

  /* ---------- toast ---------- */
  var ICON_CHECK = '<svg class="icon" viewBox="0 0 16 16"><path d="M2.5 8.5l3.5 3.5 7.5-8" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var ICON_CROSS = '<svg class="icon" viewBox="0 0 16 16"><path d="M3.5 3.5l9 9M12.5 3.5l-9 9" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>';

  function toast(message, type) {
    var box = document.getElementById('toasts');
    if (!box) return;
    var el = document.createElement('div');
    el.className = 'toast toast-' + (type === 'err' ? 'err' : 'ok');
    el.innerHTML = (type === 'err' ? ICON_CROSS : ICON_CHECK) + '<span></span>';
    el.lastChild.textContent = message;
    box.appendChild(el);
    setTimeout(function () {
      el.style.opacity = '0';
      el.style.transition = 'opacity .3s';
      setTimeout(function () { el.remove(); }, 320);
    }, 3800);
  }

  /* پیام‌های flash سرور → toast */
  document.addEventListener('DOMContentLoaded', function () {
    var flashBox = document.getElementById('flash-data');
    if (flashBox) {
      Array.prototype.forEach.call(flashBox.querySelectorAll('[data-flash]'), function (el) {
        toast(el.textContent, el.getAttribute('data-flash') === 'err' ? 'err' : 'ok');
      });
    }

    /* نمایش/مخفی‌سازی فرم‌های ویرایش */
    document.addEventListener('click', function (e) {
      var t = e.target.closest ? e.target.closest('[data-toggle-form]') : null;
      if (t) {
        var row = document.getElementById(t.getAttribute('data-toggle-form'));
        if (row) row.classList.toggle('hidden');
      }
    });

    /* تأیید حذف */
    document.addEventListener('submit', function (e) {
      var f = e.target;
      if (f.classList.contains('confirm-form')) {
        var msg = f.getAttribute('data-confirm') || 'این مورد حذف شود؟';
        if (!window.confirm(msg)) e.preventDefault();
      }
    });

    /* تقویم شمسی برای ورودی‌های data-jalali */
    Array.prototype.forEach.call(document.querySelectorAll('input[data-jalali]'), initJalaliCalendar);

    var todayBtn = document.getElementById('today-btn');
    if (todayBtn) {
      todayBtn.addEventListener('click', function () {
        var input = document.getElementById('date');
        if (input && input.getAttribute('data-today')) input.value = input.getAttribute('data-today');
      });
    }

    /* قالب‌بندی زیبای فیلد مبلغ هنگام ترک فیلد */
    Array.prototype.forEach.call(document.querySelectorAll('.money-input'), function (el) {
      el.addEventListener('blur', function () {
        var n = parseFaInt(el.value, null);
        if (n !== null) el.value = formatMoney(n);
      });
    });
  });

  /* ---------- تقویم شمسی ---------- */
  function initJalaliCalendar(input) {
    var popover = null;
    var state = null;

    function pad(n) { return (n < 10 ? '0' : '') + n; }

    function close() {
      if (popover) { popover.remove(); popover = null; }
    }

    function readInputDate() {
      var v = toEnDigits(input.value || '').replace(/-/g, '/');
      var m = v.match(/(\d{3,4})\/(\d{1,2})\/(\d{1,2})/);
      if (m) return { year: +m[1], month: +m[2], day: +m[3] };
      var t = (input.getAttribute('data-today') || '').replace(/-/g, '/');
      m = t.match(/(\d{3,4})\/(\d{1,2})\/(\d{1,2})/);
      if (m) return { year: +m[1], month: +m[2], day: +m[3] };
      return null;
    }

    function render() {
      if (!state) return;
      var wd = state.weekdays || ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج'];
      var head = '<div class="jcal-head">' +
        '<button type="button" data-nav="next" aria-label="ماه بعد">‹</button>' +
        '<span>' + state.month_name + ' ' + toFaDigits(state.year) + '</span>' +
        '<button type="button" data-nav="prev" aria-label="ماه قبل">›</button>' +
        '</div>';
      var html = head + '<table><thead><tr>';
      for (var w = 0; w < 7; w++) html += '<th>' + wd[w] + '</th>';
      html += '</tr></thead><tbody><tr>';
      var col = 0;
      for (var e = 0; e < state.first_weekday; e++) { html += '<td class="empty"><span>·</span></td>'; col++; }
      for (var d = 1; d <= state.days; d++) {
        var cls = '';
        if (state.today && state.today.year === state.year && state.today.month === state.month && state.today.day === d) cls = 'today';
        if (state.selected === d) cls += ' selected';
        html += '<td><button type="button" class="' + cls + '" data-day="' + d + '">' + toFaDigits(d) + '</button></td>';
        col++;
        if (col === 7 && d < state.days) { html += '</tr><tr>'; col = 0; }
      }
      while (col > 0 && col < 7) { html += '<td class="empty"><span>·</span></td>'; col++; }
      html += '</tr></tbody></table>';
      popover.innerHTML = html;
    }

    function load(year, month, selectedDay) {
      fetch('/api/jalali-month?year=' + year + '&month=' + month)
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (!data.ok) return;
          state = data;
          state.selected = selectedDay || 0;
          render();
        })
        .catch(function () { toast('تقویم بارگذاری نشد.', 'err'); });
    }

    function open() {
      close();
      popover = document.createElement('div');
      popover.className = 'jcal';
      input.parentNode.appendChild(popover);
      var d = readInputDate();
      load(d ? d.year : 1403, d ? d.month : 1, d ? d.day : 0);

      popover.addEventListener('click', function (e) {
        var b = e.target.closest ? e.target.closest('button') : null;
        if (!b) return;
        if (b.hasAttribute('data-day')) {
          var day = +b.getAttribute('data-day');
          input.value = state.year + '/' + pad(state.month) + '/' + pad(day);
          close();
          input.dispatchEvent(new Event('change'));
        } else if (b.getAttribute('data-nav') === 'prev') {
          load(state.prev.year, state.prev.month, 0);
        } else if (b.getAttribute('data-nav') === 'next') {
          load(state.next.year, state.next.month, 0);
        }
      });
    }

    input.addEventListener('focus', open);
    input.addEventListener('click', open);
    document.addEventListener('click', function (e) {
      if (popover && !popover.contains(e.target) && e.target !== input) close();
    });
  }

  /* خروجی برای ماژول‌های دیگر */
  window.Khatoon = {
    toFaDigits: toFaDigits,
    toEnDigits: toEnDigits,
    formatMoney: formatMoney,
    parseFaInt: parseFaInt,
    genToken: genToken,
    toast: toast
  };
})();
