// The header's "More" panel is a popover where the browser has one, and a plain disclosure
// where it has not. Either way the button says whether the panel is open, Escape closes it and
// hands the focus back to the button, and a click outside closes it.
(function () {
  const toggle = document.querySelector("[data-nav-toggle]");
  const panel = document.getElementById("nav-more");
  if (!toggle || !panel) return;

  const native =
    typeof panel.showPopover === "function" &&
    (!("popoverTargetElement" in toggle) || toggle.popoverTargetElement === panel);

  function setExpanded(open) {
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function isOpen() {
    return native ? panel.matches(":popover-open") : !panel.hidden;
  }

  function close() {
    if (!isOpen()) return false;
    if (native) panel.hidePopover();
    else panel.hidden = true;
    setExpanded(false);
    return true;
  }

  if (native) {
    panel.addEventListener("toggle", function (event) {
      setExpanded(event.newState === "open");
    });
  } else {
    panel.removeAttribute("popover");
    panel.hidden = true;
    toggle.addEventListener("click", function () {
      panel.hidden = !panel.hidden;
      setExpanded(!panel.hidden);
    });
    document.addEventListener("click", function (event) {
      if (panel.hidden) return;
      if (panel.contains(event.target) || toggle.contains(event.target)) return;
      close();
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    if (!close()) return;
    event.preventDefault();
    toggle.focus();
  });
})();
