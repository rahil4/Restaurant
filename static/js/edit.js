/* edit.js — صفحهٔ ویرایش فاکتور */
(function () {
  'use strict';
  var K = window.Khatoon;
  var $ = function (id) { return document.getElementById(id); };

  var lines = [];   // اقلام فعلی فاکتور: {itemId, foodId, name, unit, qty, removed, orphan}
  var adds = {};    // اقلام جدید از منو: foodId -> {name, price, qty}
  var discountValue = 0;
  var submitting = false;

  document.addEventListener('DOMContentLoaded', function () {
    Array.prototype.forEach.call(document.querySelectorAll('#lines-list .line-row'), function (row) {
      var line = {
        itemId: parseInt(row.dataset.itemId, 10),
        foodId: row.dataset.foodId ? parseInt(row.dataset.foodId, 10) : null,
        name: row.dataset.name,
        unit: parseInt(row.dataset.unit, 10),
        qty: parseInt(row.dataset.qty, 10),
        removed: false,
        orphan: row.classList.contains('orphan')
      };
      lines.push(line);
      row._line = line;

      var plus = row.querySelector('[data-act="plus"]');
      var minus = row.querySelector('[data-act="minus"]');
      if (plus) plus.addEventListener('click', function () {
        if (line.qty >= 999) { K.toast('حداکثر تعداد هر غذا ۹۹۹ است.', 'err'); return; }
        line.qty++;
        render();
      });
      if (minus) minus.addEventListener('click', function () {
        if (line.qty > 1) { line.qty--; render(); }
      });

      var removeBtn = row.querySelector('[data-act="remove"]');
      if (removeBtn) removeBtn.addEventListener('click', function () {
        line.removed = !line.removed;
        render();
      });
    });

    Array.prototype.forEach.call(document.querySelectorAll('#add-list .food-row'), function (row) {
      var id = parseInt(row.dataset.id, 10);
      adds[id] = { name: row.dataset.name, price: parseInt(row.dataset.price, 10), qty: 0 };
      row.querySelector('.plus').addEventListener('click', function () {
        if (adds[id].qty >= 999) { K.toast('حداکثر تعداد هر غذا ۹۹۹ است.', 'err'); return; }
        adds[id].qty++;
        render();
      });
      row.querySelector('.minus').addEventListener('click', function () {
        if (adds[id].qty > 0) { adds[id].qty--; render(); }
      });
    });

    $('discount').addEventListener('input', function () {
      var n = K.parseFaInt(this.value, 0);
      var max = subtotal();
      if (n > max && max > 0) {
        n = max;
        K.toast('تخفیف به جمع سفارش محدود شد.', 'err');
      }
      discountValue = n;
      render();
    });

    $('save-edit').addEventListener('click', submitEdit);

    /* بازگشت با Back → بازخوانی وضعیت اولیه از سرور */
    window.addEventListener('pageshow', function (e) {
      if (e.persisted) window.location.reload();
    });

    var d = K.parseFaInt($('discount').value, 0);
    discountValue = d || 0;
    render();
  });

  function subtotal() {
    var s = 0;
    lines.forEach(function (l) { if (!l.removed) s += l.unit * l.qty; });
    for (var id in adds) s += adds[id].price * adds[id].qty;
    return s;
  }

  function render() {
    var count = 0, sub = 0;

    Array.prototype.forEach.call(document.querySelectorAll('#lines-list .line-row'), function (row) {
      var line = row._line;
      row.classList.toggle('removed', line.removed);
      var qtyEl = row.querySelector('[data-qty]');
      if (qtyEl) qtyEl.textContent = K.toFaDigits(line.removed ? 0 : line.qty);
      row.querySelector('[data-line-total]').textContent = K.formatMoney(line.removed ? 0 : line.unit * line.qty);
      var removeBtn = row.querySelector('[data-act="remove"]');
      if (removeBtn) {
        removeBtn.textContent = line.removed ? 'بازگردانی' : 'حذف';
        removeBtn.classList.toggle('btn-danger', !line.removed);
        removeBtn.classList.toggle('btn-ok', line.removed);
      }
      if (!line.removed) { count += line.qty; sub += line.unit * line.qty; }
    });

    Array.prototype.forEach.call(document.querySelectorAll('#add-list .food-row'), function (row) {
      var id = parseInt(row.dataset.id, 10);
      var a = adds[id];
      row.querySelector('[data-qty]').textContent = K.toFaDigits(a.qty);
      row.classList.toggle('has-qty', a.qty > 0);
      row.querySelector('.minus').disabled = a.qty === 0;
      count += a.qty;
      sub += a.price * a.qty;
    });

    if (discountValue > sub) discountValue = sub;
    $('dock-count').textContent = K.toFaDigits(count);
    $('dock-subtotal').textContent = K.formatMoney(sub);
    $('dock-discount').textContent = K.formatMoney(discountValue);
    $('dock-total').textContent = K.formatMoney(sub - discountValue);
  }

  function submitEdit() {
    if (submitting) return;

    var items = [];
    lines.forEach(function (l) {
      if (!l.removed && l.foodId) items.push({ food_id: l.foodId, qty: l.qty });
    });
    var remove_ids = [];
    lines.forEach(function (l) {
      if (l.removed && l.orphan) remove_ids.push(l.itemId);
    });
    for (var id in adds) {
      if (adds[id].qty > 0) items.push({ food_id: parseInt(id, 10), qty: adds[id].qty });
    }

    var kept = lines.filter(function (l) { return !l.removed; }).length;
    for (var a in adds) { if (adds[a].qty > 0) kept++; }
    if (!kept) { K.toast('فاکتور باید حداقل یک قلم داشته باشد.', 'err'); return; }

    var name = $('customer-name').value.trim();
    if (name && (name.length < 2 || name.length > 80)) {
      K.toast('نام مشتری باید بین ۲ تا ۸۰ نویسه باشد.', 'err');
      return;
    }

    var payload = {
      items: items,
      remove_ids: remove_ids,
      discount: discountValue,
      customer_name: name
    };

    submitting = true;
    var btn = $('save-edit');
    btn.disabled = true;
    btn.textContent = 'در حال ذخیره…';

    fetch(btn.dataset.url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    })
      .then(function (r) { return r.json().then(function (d) { return { status: r.status, data: d }; }); })
      .then(function (res) {
        if (res.data.ok) {
          K.toast('تغییرات ذخیره شد.', 'ok');
          window.location.href = res.data.invoice_url;
        } else {
          K.toast(res.data.error || 'خطا در ذخیرهٔ تغییرات.', 'err');
        }
      })
      .catch(function () { K.toast('ارتباط با سرور برقرار نشد.', 'err'); })
      .then(function () {
        submitting = false;
        btn.disabled = false;
        btn.textContent = 'ذخیرهٔ تغییرات';
      });
  }
})();
