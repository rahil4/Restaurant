/* order.js — صفحهٔ ثبت سفارش */
(function () {
  'use strict';
  var K = window.Khatoon;

  var cart = {};              // food_id -> qty
  var foods = {};             // food_id -> {name, price}
  var token = K.genToken();
  var submitting = false;

  var $ = function (id) { return document.getElementById(id); };

  /* ---------- بارگذاری اولیه ---------- */
  document.addEventListener('DOMContentLoaded', function () {
    Array.prototype.forEach.call(document.querySelectorAll('.food-row'), function (row) {
      var id = row.dataset.id;
      foods[id] = { name: row.dataset.name, price: parseInt(row.dataset.price, 10) };
      row.querySelector('.plus').addEventListener('click', function () { changeQty(id, +1); });
      row.querySelector('.minus').addEventListener('click', function () { changeQty(id, -1); });
    });

    $('save-customer').addEventListener('change', function () {
      $('phone-wrap').classList.toggle('hidden', !this.checked);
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

    $('submit-order').addEventListener('click', submitOrder);

    /* بازگشت با دکمهٔ Back → فرم خالی شود */
    window.addEventListener('pageshow', function (e) {
      if (e.persisted) resetForm();
    });

    initCustomerSuggest();
    render();
  });

  var discountValue = 0;

  /* ---------- محاسبات ---------- */
  function subtotal() {
    var s = 0;
    for (var id in cart) s += foods[id].price * cart[id];
    return s;
  }

  function changeQty(id, delta) {
    var next = (cart[id] || 0) + delta;
    if (next > 999) { K.toast('حداکثر تعداد هر غذا ۹۹۹ است.', 'err'); return; }
    if (next <= 0) delete cart[id]; else cart[id] = next;
    render();
  }

  function render() {
    var count = 0, sub = 0;
    Array.prototype.forEach.call(document.querySelectorAll('.food-row'), function (row) {
      var id = row.dataset.id;
      var qty = cart[id] || 0;
      count += qty;
      sub += (foods[id] ? foods[id].price : 0) * qty;
      row.querySelector('[data-qty]').textContent = K.toFaDigits(qty);
      row.classList.toggle('has-qty', qty > 0);
      row.querySelector('.minus').disabled = qty === 0;
    });

    if (discountValue > sub) discountValue = sub;
    var total = sub - discountValue;

    $('dock-count').textContent = K.toFaDigits(count);
    $('dock-subtotal').textContent = K.formatMoney(sub);
    $('dock-discount').textContent = K.formatMoney(discountValue);
    $('dock-total').textContent = K.formatMoney(total);
  }

  /* ---------- پیشنهاد مشتری ---------- */
  function initCustomerSuggest() {
    var input = $('customer-name');
    var box = $('customer-suggest');
    var timer = null;
    var currentId = null;

    input.addEventListener('input', function () {
      currentId = null;
      clearTimeout(timer);
      var q = input.value.trim();
      if (q.length < 1) { box.classList.add('hidden'); return; }
      timer = setTimeout(function () {
        fetch('/api/customers?q=' + encodeURIComponent(q) + '&limit=6')
          .then(function (r) { return r.json(); })
          .then(function (data) {
            box.innerHTML = '';
            if (!data.ok || !data.customers.length) { box.classList.add('hidden'); return; }
            data.customers.forEach(function (c) {
              var item = document.createElement('div');
              item.className = 'suggest-item';
              item.setAttribute('role', 'option');
              var nameSpan = document.createElement('span');
              nameSpan.textContent = c.name;
              item.appendChild(nameSpan);
              if (c.phone) {
                var p = document.createElement('span');
                p.className = 's-phone';
                p.textContent = ' — ' + K.toFaDigits(c.phone);
                item.appendChild(p);
              }
              item.addEventListener('click', function () {
                input.value = c.name;
                currentId = c.id;
                box.classList.add('hidden');
              });
              box.appendChild(item);
            });
            box.classList.remove('hidden');
          })
          .catch(function () {});
      }, 220);
    });

    document.addEventListener('click', function (e) {
      if (!box.contains(e.target) && e.target !== input) box.classList.add('hidden');
    });

    input.addEventListener('blur', function () {
      setTimeout(function () {
        if (currentId) input.dataset.customerId = currentId;
      }, 150);
    });
  }

  /* ---------- ثبت سفارش ---------- */
  function resetForm() {
    cart = {};
    token = K.genToken();
    discountValue = 0;
    $('discount').value = '0';
    $('customer-name').value = '';
    $('customer-phone').value = '';
    $('save-customer').checked = false;
    $('phone-wrap').classList.add('hidden');
    if ($('cashier-user')) $('cashier-user').value = '';
    render();
  }

  function submitOrder() {
    if (submitting) return;

    var items = [];
    for (var id in cart) items.push({ food_id: parseInt(id, 10), qty: cart[id] });
    if (!items.length) { K.toast('حداقل یک غذا انتخاب کنید.', 'err'); return; }
    if (items.length > 100) { K.toast('حداکثر ۱۰۰ غذای متفاوت مجاز است.', 'err'); return; }

    var name = $('customer-name').value.trim();
    if (name && (name.length < 2 || name.length > 80)) {
      K.toast('نام مشتری باید بین ۲ تا ۸۰ نویسه باشد.', 'err');
      return;
    }
    var phone = $('customer-phone').value.trim();
    if (phone && !/^\+?[0-9]{8,15}$/.test(K.toEnDigits(phone))) {
      K.toast('شمارهٔ تلفن نامعتبر است.', 'err');
      return;
    }

    var payload = {
      token: token,
      items: items,
      discount: discountValue,
      customer_name: name,
      customer_phone: phone,
      save_customer: $('save-customer').checked
    };
    var pickedId = $('customer-name').dataset.customerId;
    if (pickedId) payload.customer_id = parseInt(pickedId, 10);
    var sessEl = $('session-id');
    if (sessEl && sessEl.value) payload.session_id = parseInt(sessEl.value, 10);
    var cashierEl = $('cashier-user');
    if (cashierEl && cashierEl.value) payload.cashier_user_id = parseInt(cashierEl.value, 10);

    submitting = true;
    var btn = $('submit-order');
    btn.disabled = true;
    btn.textContent = 'در حال ثبت…';

    fetch('/api/orders', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    })
      .then(function (r) { return r.json().then(function (d) { return { status: r.status, data: d }; }); })
      .then(function (res) {
        if (res.data.ok) {
          resetForm();
          window.location.href = res.data.table_url || res.data.invoice_url;
        } else {
          K.toast(res.data.error || 'خطا در ثبت سفارش.', 'err');
        }
      })
      .catch(function () { K.toast('ارتباط با سرور برقرار نشد. دوباره تلاش کنید.', 'err'); })
      .then(function () {
        submitting = false;
        btn.disabled = false;
        btn.textContent = 'ثبت سفارش';
      });
  }
})();
