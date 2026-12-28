document.addEventListener("DOMContentLoaded", () => {
  const passwordInput = document.querySelector("[data-register-password]");
  const confirmationInput = document.querySelector("[data-register-confirmation]");
  const passwordToggle = document.querySelector("[data-register-password-toggle]");
  const confirmationToggle = document.querySelector("[data-register-confirmation-toggle]");
  const passwordMeter = document.querySelector("[data-password-meter]");
  const passwordHint = document.querySelector("[data-password-hint]");
  const passwordMatch = document.querySelector("[data-password-match]");

  const connectPasswordToggle = (input, button) => {
    if (!input || !button) {
      return;
    }

    button.addEventListener("click", () => {
      const shouldShowPassword = input.type === "password";
      input.type = shouldShowPassword ? "text" : "password";
      button.textContent = shouldShowPassword ? "Hide" : "Show";
      button.setAttribute(
        "aria-label",
        `${shouldShowPassword ? "Hide" : "Show"} ${input === passwordInput ? "password" : "password confirmation"}`,
      );
      button.setAttribute("aria-pressed", String(shouldShowPassword));
    });
  };

  connectPasswordToggle(passwordInput, passwordToggle);
  connectPasswordToggle(confirmationInput, confirmationToggle);

  const updatePasswordFeedback = () => {
    if (passwordInput && passwordMeter && passwordHint) {
      const length = passwordInput.value.length;
      const progress = Math.min((length / 12) * 100, 100);
      passwordMeter.style.width = `${progress}%`;
      passwordMeter.style.backgroundColor =
        length >= 12 ? "var(--nk-gh-green)" : length >= 8 ? "var(--nk-gold)" : "var(--nk-gh-red)";
      passwordHint.textContent =
        length >= 12 ? "Minimum length met." : "Use at least 12 characters.";
    }

    if (confirmationInput && passwordMatch) {
      const confirmation = confirmationInput.value;
      const matches = confirmation.length > 0 && confirmation === (passwordInput?.value || "");
      passwordMatch.textContent = confirmation
        ? matches
          ? "Passwords match."
          : "Passwords do not match yet."
        : "";
      passwordMatch.classList.toggle("is-match", matches);
      passwordMatch.classList.toggle("is-mismatch", Boolean(confirmation) && !matches);
    }
  };

  passwordInput?.addEventListener("input", updatePasswordFeedback);
  confirmationInput?.addEventListener("input", updatePasswordFeedback);

  const registrationForm = document.querySelector("[data-register-form]");
  const submitButton = document.getElementById("register-submit");

  registrationForm?.addEventListener("submit", () => {
    if (!submitButton || submitButton.disabled) {
      return;
    }

    submitButton.disabled = true;
    submitButton.value = "Creating account...";
    submitButton.setAttribute("aria-busy", "true");
  });
});
