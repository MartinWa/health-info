// Client guards: a double-tap guard on dose rows, a back button, the panel metric's fields
// and a dirty-form prompt.
document.addEventListener("DOMContentLoaded", () => {
  // One tap logs a dose; a second tap while the first post is in flight is dropped. The button
  // that was pressed goes quiet as well, and says so where it has words to swap.
  document.querySelectorAll("form[data-once]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.submitting) {
        event.preventDefault();
        return;
      }
      form.dataset.submitting = "1";
      const button = event.submitter || form.querySelector("button[type=submit]");
      if (!button) return;
      if (button.dataset.labelBusy) {
        button.dataset.labelIdle = button.textContent.trim();
        button.textContent = button.dataset.labelBusy;
      }
      button.disabled = true;
    });
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form[data-once]").forEach((form) => {
      delete form.dataset.submitting;
      form.querySelectorAll("button[type=submit]").forEach((button) => {
        button.disabled = false;
        if (!button.dataset.labelIdle) return;
        button.textContent = button.dataset.labelIdle;
        delete button.dataset.labelIdle;
      });
    });
  });

  // "Back" and "Cancel" go one page back; a javascript: href would need an inline script.
  document.querySelectorAll("[data-back]").forEach((button) => {
    button.addEventListener("click", () => history.back());
  });

  // A panel metric has no value of its own: its number box is hidden and left out of the
  // POST. The server still rejects a value sent for a panel.
  document.querySelectorAll("select[data-panel-metrics]").forEach((select) => {
    const scope = select.closest("form") || document;
    const value = scope.querySelector("[name=value]");
    if (!value) return;
    const row = value.closest(".field") || value;
    const panels = select.dataset.panelMetrics.split(" ");
    const sync = () => {
      const panel = panels.includes(select.value);
      row.hidden = panel;
      value.disabled = panel;
    };
    select.addEventListener("change", sync);
    sync();
  });

  // Dirty-form guard: leaving a half-filled form asks first.
  const form = document.querySelector('form.record-form[method="post"]');
  if (!form) return;
  const snapshot = () => new URLSearchParams(new FormData(form)).toString();
  const initial = snapshot();
  let submitting = false;
  form.addEventListener("submit", () => {
    submitting = true;
  });
  window.addEventListener("beforeunload", (event) => {
    if (submitting || snapshot() === initial) return;
    event.preventDefault();
    event.returnValue = "";
  });
});
