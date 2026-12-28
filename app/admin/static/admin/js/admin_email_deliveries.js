document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-delivery-retry-form]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.submitted === "true") {
        event.preventDefault();
        return;
      }

      if (!window.confirm(form.dataset.confirmMessage)) {
        event.preventDefault();
        return;
      }

      form.dataset.submitted = "true";
      const button = form.querySelector('button[type="submit"]');
      if (button) {
        button.disabled = true;
        button.textContent = "Retrying...";
      }
    });
  });
});
