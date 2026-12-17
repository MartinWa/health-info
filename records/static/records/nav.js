// Each header group is a popover where the browser has one, and a plain disclosure where it
// has not. Either way the button says whether its panel is open, only one panel is open at a
// time, Escape closes it and hands the focus back to the button, and a click outside closes.
(function () {
  const pairs = [];
  document.querySelectorAll("[data-nav-toggle]").forEach(function (toggle) {
    const panel = document.getElementById(toggle.getAttribute("aria-controls"));
    if (panel) pairs.push({ toggle: toggle, panel: panel });
  });
  if (!pairs.length) return;

  const native = typeof HTMLElement.prototype.showPopover === "function";

  function setExpanded(pair, open) {
    pair.toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function isOpen(pair) {
    return native ? pair.panel.matches(":popover-open") : !pair.panel.hidden;
  }

  function close(pair) {
    if (!isOpen(pair)) return false;
    if (native) pair.panel.hidePopover();
    else pair.panel.hidden = true;
    setExpanded(pair, false);
    return true;
  }

  function closeAll() {
    let closed = null;
    pairs.forEach(function (pair) {
      if (close(pair)) closed = pair;
    });
    return closed;
  }

  if (native) {
    pairs.forEach(function (pair) {
      pair.panel.addEventListener("toggle", function (event) {
        setExpanded(pair, event.newState === "open");
      });
    });
  } else {
    pairs.forEach(function (pair) {
      pair.panel.removeAttribute("popover");
      pair.panel.hidden = true;
      pair.toggle.addEventListener("click", function () {
        const wasOpen = !pair.panel.hidden;
        closeAll();
        pair.panel.hidden = wasOpen;
        setExpanded(pair, !wasOpen);
      });
    });
    document.addEventListener("click", function (event) {
      pairs.forEach(function (pair) {
        if (pair.panel.hidden) return;
        if (pair.panel.contains(event.target) || pair.toggle.contains(event.target)) return;
        close(pair);
      });
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    const closed = closeAll();
    if (!closed) return;
    event.preventDefault();
    closed.toggle.focus();
  });
})();
