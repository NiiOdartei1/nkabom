document.addEventListener("DOMContentLoaded", () => {
  const status = document.querySelector("[data-notification-status]");

  document.querySelectorAll("form[data-notification-action]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.submitting === "true") {
        event.preventDefault();
        return;
      }

      form.dataset.submitting = "true";
      const button = form.querySelector('button[type="submit"]');
      if (button) {
        button.disabled = true;
        button.textContent = form.dataset.pendingLabel || "Updating...";
      }

      if (status) {
        status.textContent = "Updating notification status...";
      }
    });
  });
});
