// The question "is there a newer release?" is asked only by a page whose footer carries the
// link, so a build from an untagged checkout never calls GitHub, and a failed call stays silent.
(function () {
  const link = document.querySelector("[data-release-status-url]");
  if (!link) return;

  const controller = new AbortController();
  const timeout = setTimeout(function () {
    controller.abort();
  }, 5000);

  fetch(link.dataset.releaseStatusUrl, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal: controller.signal,
  })
    .then(function (response) {
      return response.ok ? response.json() : null;
    })
    .then(function (status) {
      if (status && status.update_available === true) {
        link.querySelector("[data-update-indicator]").hidden = false;
      }
    })
    .catch(function () {})
    .finally(function () {
      clearTimeout(timeout);
    });
})();
