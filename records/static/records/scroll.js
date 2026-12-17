// Logging a dose reloads the page it was logged from. Remember where the reader was, and
// put them back there.
(function () {
  const storageKey = "health-info:scroll";

  const saved = window.sessionStorage.getItem(storageKey);
  if (saved !== null) {
    window.sessionStorage.removeItem(storageKey);
    const offset = Number.parseInt(saved, 10);
    if (!Number.isNaN(offset)) window.scrollTo(0, offset);
  }

  function samePage(url) {
    return url.pathname === window.location.pathname;
  }

  function remember() {
    window.sessionStorage.setItem(storageKey, String(window.scrollY));
  }

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest("a[href]");
    if (!link || link.target || link.hasAttribute("download")) return;
    if (!samePage(new URL(link.href, window.location.href))) return;
    remember();
  });

  document.addEventListener("submit", function (event) {
    if (!event.target) return;
    const keeps = event.target.hasAttribute("data-keep-scroll");
    if (!keeps && !samePage(new URL(event.target.action, window.location.href))) return;
    remember();
  });

  document.addEventListener("change", function (event) {
    const form = event.target && event.target.form;
    if (!form || !form.hasAttribute("data-filter-form")) return;
    remember();
  });
})();
