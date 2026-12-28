(() => {
  const password = document.getElementById("admin-password");
  const toggle = document.querySelector("[data-password-toggle]");
  if (password && toggle) {
    toggle.addEventListener("click", () => {
      const showing = password.type === "password";
      password.type = showing ? "text" : "password";
      toggle.textContent = showing ? "Hide" : "Show";
      toggle.setAttribute("aria-label", showing ? "Hide password" : "Show password");
      toggle.setAttribute("aria-pressed", String(showing));
    });
  }

  const form = document.querySelector("[data-admin-login-form]");
  if (form) {
    form.addEventListener("submit", () => {
      const button = form.querySelector('button[type="submit"], input[type="submit"]');
      const status = form.querySelector("[data-login-status]");
      if (button) {
        button.disabled = true;
        if (button instanceof HTMLInputElement) {
          button.value = button.dataset.loadingLabel || "Signing in...";
        } else {
          button.textContent = button.dataset.loadingLabel || "Signing in...";
        }
      }
      form.setAttribute("aria-busy", "true");
      if (status) {
        status.textContent = "Signing in securely...";
      }
    });
  }
})();
