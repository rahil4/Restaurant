/* رفتار مشترک پوستهٔ غیرحسابداری: تم، منوی موبایل و اعلان‌های کوچک. */
(function () {
  'use strict';
  function byId(id) { return document.getElementById(id); }
  function dark() { return document.documentElement.classList.contains('dark'); }
  function notify(message) {
    if (window.Khatoon && window.Khatoon.toast) { window.Khatoon.toast(message, 'ok'); return; }
    var box = byId('toast');
    if (!box) return;
    box.textContent = message;
    box.classList.add('show');
    setTimeout(function () { box.classList.remove('show'); }, 2200);
  }
  var theme = byId('themeToggle');
  if (theme) theme.addEventListener('click', function () {
    var isDark = document.documentElement.classList.toggle('dark');
    try { localStorage.setItem('khatoon-accounting-theme', isDark ? 'dark' : 'light'); } catch (e) {}
    notify(isDark ? 'تم تیره خاتون فعال شد' : 'تم روشن خاتون فعال شد');
  });
  var toggle = byId('menuToggle');
  var closeButton = byId('sidebarClose');
  var sidebar = byId('sidebar');
  function closeSidebar() { if (sidebar) sidebar.classList.remove('open'); }
  if (toggle && sidebar) toggle.addEventListener('click', function () { sidebar.classList.toggle('open'); });
  if (closeButton) closeButton.addEventListener('click', closeSidebar);
  document.addEventListener('click', function (event) {
    if (sidebar && sidebar.classList.contains('open') && !sidebar.contains(event.target) &&
        (!toggle || !toggle.contains(event.target)) && (!closeButton || !closeButton.contains(event.target))) closeSidebar();
  });
})();
