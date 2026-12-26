/* accounting/app.js — رفتار تعاملی ماژول حسابداری خاتون */
(function () {
  'use strict';

  var numberFormatter = new Intl.NumberFormat('fa-IR');
  var menu = Array.isArray(window.KHATOON_MENU) ? window.KHATOON_MENU : [];
  var lines = [];
  var toastTimer = null;

  function fmt(value) {
    return numberFormatter.format(Math.round(Number(value) || 0));
  }
  function faNum(value) {
    return numberFormatter.format(Number(value) || 0);
  }
  function byId(id) { return document.getElementById(id); }

  function toast(message, type) {
    var box = byId('toast');
    if (!box) return;
    box.textContent = message;
    box.classList.toggle('toast-err', type === 'err');
    box.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { box.classList.remove('show'); }, 2700);
  }
  window.toast = toast;

  /* ---------- تم تیره/روشن و ماندگاری ---------- */
  function dark() { return document.documentElement.classList.contains('dark'); }
  function updateThemeButton() {
    var button = byId('themeToggle');
    if (button) {
      button.title = dark() ? 'فعال‌سازی حالت روشن' : 'فعال‌سازی حالت تیره';
      button.setAttribute('aria-pressed', dark() ? 'true' : 'false');
    }
  }
  function toggleTheme() {
    var isDark = document.documentElement.classList.toggle('dark');
    try { localStorage.setItem('khatoon-accounting-theme', isDark ? 'dark' : 'light'); } catch (e) {}
    updateThemeButton();
    toast(isDark ? 'تم تیره خاتون فعال شد' : 'تم روشن خاتون فعال شد');
  }
  function saveTheme() {
    try { localStorage.setItem('khatoon-accounting-theme', dark() ? 'dark' : 'light'); } catch (e) {}
    toast('تنظیمات تم ذخیره شد');
  }
  window.toggleTheme = toggleTheme;
  window.saveTheme = saveTheme;
  var themeButton = byId('themeToggle');
  if (themeButton) themeButton.addEventListener('click', toggleTheme);
  updateThemeButton();

  /* ---------- مودال‌ها ---------- */
  function openModal(id) {
    var overlay = byId(id);
    if (!overlay) return;
    overlay.classList.add('open');
    if (id === 'invoiceModal') renderLines();
    var first = overlay.querySelector('input:not([type="hidden"]), select, button');
    if (first) first.focus();
  }
  function closeModal(id) {
    var overlay = byId(id);
    if (overlay) overlay.classList.remove('open');
  }
  window.openModal = openModal;
  window.closeModal = closeModal;
  document.querySelectorAll('[data-close-modal]').forEach(function (button) {
    button.addEventListener('click', function () { closeModal(button.dataset.closeModal); });
  });
  document.querySelectorAll('.overlay').forEach(function (overlay) {
    overlay.addEventListener('click', function (event) {
      if (event.target === overlay) overlay.classList.remove('open');
    });
  });
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') document.querySelectorAll('.overlay.open').forEach(function (o) { o.classList.remove('open'); });
  });

  /* ---------- سازندهٔ فاکتور ---------- */
  var itemSelect = byId('invItem');
  if (itemSelect) {
    menu.forEach(function (item) {
      var option = document.createElement('option');
      option.value = item.id;
      option.textContent = item.name + ' — ' + fmt(item.price_toman) + ' تومان';
      itemSelect.appendChild(option);
    });
  }

  function discountValue() {
    var input = byId('invDiscount');
    var value = input ? Number(input.value) : 0;
    if (!Number.isFinite(value)) value = 0;
    return Math.min(100, Math.max(0, value));
  }

  function calculate() {
    var subtotal = lines.reduce(function (sum, line) { return sum + line.unitPrice * line.qty; }, 0);
    var discount = discountValue();
    var afterDiscount = subtotal * (1 - discount / 100);
    var tax = afterDiscount * 0.10;
    var grand = Math.round((afterDiscount + tax) / 1000) * 1000;
    if (byId('tSub')) byId('tSub').textContent = fmt(subtotal) + ' تومان';
    if (byId('tDiscount')) byId('tDiscount').textContent = faNum(discount) + '٪';
    if (byId('tTax')) byId('tTax').textContent = fmt(tax) + ' تومان';
    if (byId('tGrand')) byId('tGrand').textContent = fmt(grand) + ' تومان';
    return { subtotal: subtotal, discount: discount, tax: tax, total: grand };
  }

  function renderLines() {
    var box = byId('invLines');
    if (!box) return;
    box.textContent = '';
    if (!lines.length) {
      var empty = document.createElement('div');
      empty.className = 'empty-note';
      empty.textContent = 'هنوز قلمی اضافه نشده است';
      box.appendChild(empty);
    } else {
      lines.forEach(function (line, index) {
        var row = document.createElement('div');
        row.className = 'inv-line';
        var name = document.createElement('span');
        name.className = 'line-name';
        name.textContent = line.name + ' × ' + faNum(line.qty);
        var amount = document.createElement('span');
        amount.className = 'amt';
        amount.textContent = fmt(line.unitPrice * line.qty) + ' تومان';
        var remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'rm';
        remove.title = 'حذف';
        remove.textContent = '×';
        remove.addEventListener('click', function () { lines.splice(index, 1); renderLines(); });
        row.appendChild(name); row.appendChild(amount); row.appendChild(remove);
        box.appendChild(row);
      });
    }
    var hidden = byId('invItemsJson');
    if (hidden) hidden.value = JSON.stringify(lines);
    calculate();
  }

  var addLine = byId('addLineBtn');
  if (addLine) addLine.addEventListener('click', function () {
    if (lines.length >= 100) {
      toast('فاکتور نمی‌تواند بیش از ۱۰۰ قلم داشته باشد', 'err');
      return;
    }
    var item = menu.find(function (entry) { return entry.id === itemSelect.value; });
    var qtyInput = byId('invQty');
    var qty = Number(qtyInput.value);
    if (!item || !Number.isInteger(qty) || qty < 1 || qty > 999) {
      toast('قلم و تعداد معتبر را انتخاب کنید', 'err');
      return;
    }
    lines.push({ menuItemId: item.id, name: item.name, unitPrice: item.price_toman, qty: qty });
    renderLines();
  });
  if (byId('invDiscount')) byId('invDiscount').addEventListener('input', calculate);
  var invoiceForm = byId('invoiceForm');
  if (invoiceForm) invoiceForm.addEventListener('submit', function (event) {
    if (!lines.length) {
      event.preventDefault();
      toast('ابتدا حداقل یک قلم به فاکتور اضافه کنید', 'err');
      return;
    }
    byId('invItemsJson').value = JSON.stringify(lines);
  });
  renderLines();

  /* ---------- جست‌وجوی زندهٔ فاکتورها ---------- */
  var search = byId('searchInput');
  function searchText(value) {
    return String(value || '')
      .replace(/[٠-٩]/g, function (digit) { return String('٠١٢٣٤٥٦٧٨٩'.indexOf(digit)); })
      .replace(/[۰-۹]/g, function (digit) { return String('۰۱۲۳۴۵۶۷۸۹'.indexOf(digit)); })
      .replace(/ي/g, 'ی').replace(/ك/g, 'ک').replace(/[أإ]/g, 'ا')
      .replace(/ة/g, 'ه').replace(/ى/g, 'ی').replace(/\u200c/g, '')
      .replace(/[#٬,\s]/g, '').toLowerCase();
  }
  function filterInvoices() {
    if (!search || !byId('invoiceRows')) return;
    var query = searchText(search.value.trim());
    byId('invoiceRows').querySelectorAll('tr').forEach(function (row) {
      row.style.display = (!query || searchText(row.textContent).indexOf(query) !== -1) ? '' : 'none';
    });
  }
  if (search) {
    search.addEventListener('input', filterInvoices);
    filterInvoices();
  }

  /* ---------- کپی کد رنگ ---------- */
  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).catch(function () { fallbackCopy(text); });
    } else fallbackCopy(text);
  }
  function fallbackCopy(text) {
    var area = document.createElement('textarea');
    area.value = text; area.style.position = 'fixed'; area.style.opacity = '0';
    document.body.appendChild(area); area.select();
    try { document.execCommand('copy'); } catch (e) {}
    area.remove();
  }
  function copyHex(hex) {
    copyText(hex);
    toast('کد رنگ کپی شد: ' + hex);
  }
  window.copyHex = copyHex;
  document.querySelectorAll('.swatch[data-hex]').forEach(function (swatch) {
    swatch.addEventListener('click', function () { copyHex(swatch.dataset.hex); });
  });

  /* ---------- اعلان‌ها و منوی موبایل ---------- */
  var notification = byId('notificationBtn');
  if (notification) notification.addEventListener('click', function () {
    var count = document.querySelectorAll('.badge.low').length;
    toast(count ? faNum(count) + ' اعلان جدید: هشدار موجودی انبار' : 'اعلان جدیدی نیست');
  });
  var menuToggle = byId('menuToggle');
  var sidebarClose = byId('sidebarClose');
  var sidebar = byId('sidebar');
  function closeSidebar() { if (sidebar) sidebar.classList.remove('open'); }
  if (menuToggle && sidebar) menuToggle.addEventListener('click', function () { sidebar.classList.toggle('open'); });
  if (sidebarClose) sidebarClose.addEventListener('click', closeSidebar);
  document.addEventListener('click', function (event) {
    if (sidebar && sidebar.classList.contains('open') && !sidebar.contains(event.target) &&
        (!menuToggle || !menuToggle.contains(event.target)) &&
        (!sidebarClose || !sidebarClose.contains(event.target))) closeSidebar();
  });

  /* ---------- پیام‌های سرور ---------- */
  document.querySelectorAll('#flash-data [data-flash]').forEach(function (element) {
    toast(element.textContent, element.dataset.flash === 'err' ? 'err' : 'ok');
  });
  var requestedModal = new URLSearchParams(window.location.search).get('modal');
  if (requestedModal) openModal(requestedModal.endsWith('Modal') ? requestedModal : requestedModal + 'Modal');

  window.KhatoonAccounting = { calculate: calculate, renderLines: renderLines, lines: lines };
})();
