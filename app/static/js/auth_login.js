document.addEventListener("DOMContentLoaded", () => {
  const passwordInput = document.querySelector("[data-login-password]");
  const passwordToggle = document.querySelector("[data-login-password-toggle]");

  if (passwordInput && passwordToggle) {
    passwordToggle.addEventListener("click", () => {
      const shouldShowPassword = passwordInput.type === "password";
      passwordInput.type = shouldShowPassword ? "text" : "password";
      passwordToggle.textContent = shouldShowPassword ? "Hide" : "Show";
      passwordToggle.setAttribute("aria-label", `${shouldShowPassword ? "Hide" : "Show"} password`);
      passwordToggle.setAttribute("aria-pressed", String(shouldShowPassword));
    });
  }

  const loginForm = document.querySelector("[data-login-form]");
  const submitButton = document.getElementById("login-submit");

  if (loginForm && submitButton) {
    loginForm.addEventListener("submit", () => {
      if (submitButton.disabled) {
        return;
      }

      submitButton.disabled = true;
      submitButton.value = "Signing in...";
      submitButton.setAttribute("aria-busy", "true");
    });
  }
});
