// Copy a token to the clipboard. Where clipboard access is refused (an insecure origin, a
// browser without the API) the text is selected instead, so Ctrl+C does the same thing.
(function () {
  function copyText(text) {
    return new Promise(function (resolve, reject) {
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(resolve).catch(reject);
        return;
      }
      const field = document.createElement("textarea");
      field.value = text;
      field.setAttribute("readonly", "");
      field.className = "copy-buffer";
      document.body.appendChild(field);
      field.select();
      let copied = false;
      try {
        copied = document.execCommand("copy");
      } catch (error) {
        copied = false;
      }
      document.body.removeChild(field);
      if (copied) resolve();
      else reject();
    });
  }

  document.querySelectorAll("[data-copy]").forEach(function (button) {
    const label = button.dataset.copyLabel;
    button.addEventListener("click", function () {
      const target = document.querySelector(button.dataset.copy);
      if (!target) return;
      copyText(target.textContent.trim())
        .then(function () {
          button.textContent = button.dataset.copiedLabel;
          window.setTimeout(function () {
            button.textContent = label;
          }, 1500);
        })
        .catch(function () {
          const selection = window.getSelection();
          if (selection) selection.selectAllChildren(target);
          button.textContent = button.dataset.fallbackLabel;
          window.setTimeout(function () {
            button.textContent = label;
          }, 4000);
        });
    });
  });

  const secret = document.querySelector("[data-autofocus]");
  if (secret) secret.focus();
})();
