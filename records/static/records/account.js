// The account menu is a popover where the browser has one. Where it has not, the panel is a
// plain disclosure under its button, driven from here.
(function () {
  const toggle = document.querySelector("[data-account-toggle]");
  const panel = document.getElementById("account-menu");
  if (!toggle || !panel) return;

  const hasApi = typeof panel.showPopover === "function";
  const resolves = !("popoverTargetElement" in toggle) || toggle.popoverTargetElement === panel;
  if (hasApi && resolves) return;

  panel.removeAttribute("popover");
  panel.hidden = true;
  toggle.setAttribute("aria-expanded", "false");

  function setOpen(open) {
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  toggle.addEventListener("click", function () {
    setOpen(panel.hidden);
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || panel.hidden) return;
    setOpen(false);
    toggle.focus();
  });

  document.addEventListener("click", function (event) {
    if (panel.hidden) return;
    if (panel.contains(event.target) || toggle.contains(event.target)) return;
    setOpen(false);
  });
})();
