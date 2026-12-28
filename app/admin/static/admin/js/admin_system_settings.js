document.querySelectorAll("[data-system-setting-form]").forEach((form) => {
  form.addEventListener("submit", () => {
    if (form.dataset.submitting === "true") {
      return;
    }

    const button = form.querySelector('button[type="submit"]');
    if (!button || button.disabled) {
      return;
    }

    form.dataset.submitting = "true";
    button.disabled = true;
    button.textContent = button.dataset.savingLabel || "Saving...";

    const status = form.querySelector("[data-setting-status]");
    if (status) {
      status.textContent = "Saving setting...";
    }
  });
});
