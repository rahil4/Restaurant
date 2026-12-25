/* tables.js — سالن رستوران: تایمر تخت‌ها و باز کردن تخت */
(function () {
  'use strict';
  var K = window.Khatoon;

  /* ---------- تایمرهای زنده ---------- */
  var timers = [];
  Array.prototype.forEach.call(document.querySelectorAll('[data-timer]'), function (el) {
    timers.push({
      el: el,
      opened: parseFloat(el.dataset.openedEpoch),
      offset: parseFloat(el.dataset.serverNow) - Date.now() / 1000
    });
  });

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function fmtDuration(sec) {
    sec = Math.max(0, Math.floor(sec));
    var h = Math.floor(sec / 3600);
    var m = Math.floor((sec % 3600) / 60);
    var s = sec % 60;
    return K.toFaDigits(pad(h) + ':' + pad(m) + ':' + pad(s));
  }

  function tick() {
    timers.forEach(function (t) {
      var elapsed = Date.now() / 1000 + t.offset - t.opened;
      t.el.textContent = fmtDuration(elapsed);
    });
  }
  if (timers.length) {
    tick();
    setInterval(tick, 1000);
  }

  /* ---------- کلیک روی کارت تخت ---------- */
  Array.prototype.forEach.call(document.querySelectorAll('[data-table-card]'), function (card) {
    function fromControl(e) {
      return e.target.closest && e.target.closest('a, button');
    }

    function activate() {
      if (card.dataset.open === '1') {
        window.location.href = card.dataset.url;
        return;
      }
      /* تخت خالی: باز کردن تخت (ثبت ساعت ورود + شروع تایمر) و ورود به پنجرهٔ تخت */
      fetch(card.dataset.openUrl, {
        method: 'POST',
        headers: { 'X-Requested-With': 'fetch' }
      })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (d.ok) {
            window.location.href = d.url;
          } else {
            K.toast(d.error || 'باز کردن تخت ممکن نشد.', 'err');
          }
        })
        .catch(function () { K.toast('ارتباط با سرور برقرار نشد.', 'err'); });
    }

    card.addEventListener('click', function (e) {
      if (!fromControl(e)) activate();
    });
    card.addEventListener('keydown', function (e) {
      if (fromControl(e)) return;
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        activate();
      }
    });
  });
})();
