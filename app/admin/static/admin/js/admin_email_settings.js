(() => {
  document.querySelectorAll("[data-email-config-form]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.submitting === "true") {
        event.preventDefault();
        return;
      }

      const toggleId = form.dataset.confirmToggle;
      const toggle = toggleId ? document.getElementById(toggleId) : null;
      const availabilityChanged = toggle
        && String(toggle.checked) !== form.dataset.currentEnabled;
      if (
        (availabilityChanged || form.dataset.confirmMessage && !toggle)
        && !window.confirm(form.dataset.confirmMessage)
      ) {
        event.preventDefault();
        return;
      }

      form.dataset.submitting = "true";
      form.querySelectorAll('button[type="submit"]').forEach((button) => {
        button.disabled = true;
        button.setAttribute("aria-disabled", "true");
      });
    });
  });
})();
