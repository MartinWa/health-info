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

  // The panel sits under its own button, clamped so a narrow window still shows all of it.
  function place(pair) {
    const box = pair.toggle.getBoundingClientRect();
    const room = window.innerWidth - pair.panel.offsetWidth - 8;
    const top = box.bottom + 8;
    pair.panel.style.left = Math.max(8, Math.min(box.left, room)) + "px";
    pair.panel.style.top = top + "px";
    pair.panel.style.maxHeight = Math.max(120, window.innerHeight - top - 12) + "px";
  }

  function replaceOpen() {
    pairs.forEach(function (pair) {
      if (isOpen(pair)) place(pair);
    });
  }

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
        if (event.newState === "open") place(pair);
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
        if (!wasOpen) place(pair);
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

  window.addEventListener("scroll", replaceOpen, { passive: true });
  window.addEventListener("resize", replaceOpen);

  document.addEventListener(
    "keydown",
    function (event) {
      if (event.key !== "Escape") return;
      const closed = closeAll();
      if (!closed) return;
      event.preventDefault();
      closed.toggle.focus();
    },
    true
  );
})();
