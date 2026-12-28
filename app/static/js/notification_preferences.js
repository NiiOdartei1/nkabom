document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector("form[data-preference-form]");
  const status = document.querySelector("[data-preference-status]");

  if (!form) {
    return;
  }

  form.addEventListener("submit", (event) => {
    if (form.dataset.submitting === "true") {
      event.preventDefault();
      return;
    }

    form.dataset.submitting = "true";
    const button = form.querySelector('button[type="submit"]');
    if (button) {
      button.disabled = true;
      button.textContent = form.dataset.savingLabel || "Saving...";
    }

    if (status) {
      status.textContent = "Saving notification preferences...";
    }
  });
});
