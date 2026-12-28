(function () {
  "use strict";

  var initializedForms = new WeakSet();

  function initialize(root) {
    root.querySelectorAll("form[data-request-action]").forEach(function (form) {
      if (initializedForms.has(form)) return;
      initializedForms.add(form);

      form.addEventListener("submit", function (event) {
        var message = form.getAttribute("data-confirm");
        if (message && !window.confirm(message)) {
          event.preventDefault();
          return;
        }

        if (form.dataset.submitting === "true") {
          event.preventDefault();
          return;
        }

        form.dataset.submitting = "true";
        form.setAttribute("aria-busy", "true");
        form.querySelectorAll('button[type="submit"]').forEach(function (button) {
          button.disabled = true;
        });
      });
    });
  }

  window.NkabomNetworkRequestActions = { initialize: initialize };
})();
