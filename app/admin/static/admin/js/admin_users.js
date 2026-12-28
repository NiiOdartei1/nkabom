(() => {
  const dialog = document.getElementById("account-confirm-dialog");
  const message = document.getElementById("account-confirm-message");
  const confirmButton = document.querySelector("[data-confirm-submit]");
  const cancelButton = document.querySelector("[data-confirm-cancel]");
  let pendingForm = null;

  document.querySelectorAll("[data-account-confirmation]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.confirmed === "true") {
        return;
      }

      event.preventDefault();
      const action = form.dataset.actionLabel;
      const accountName = form.dataset.accountName;
      const confirmation =
        action === "suspend"
          ? `Suspend ${accountName}? This will invalidate the account's active sessions.`
          : `Reactivate ${accountName}? Existing sessions will remain signed out.`;
      const isSuspension = action === "suspend";

      if (!dialog || typeof dialog.showModal !== "function") {
        if (window.confirm(confirmation)) {
          form.dataset.confirmed = "true";
          form.requestSubmit();
        }
        return;
      }

      pendingForm = form;
      message.textContent = confirmation;
      confirmButton.textContent = isSuspension
        ? "Suspend account"
        : "Reactivate account";
      confirmButton.classList.toggle("users-action-danger", isSuspension);
      confirmButton.classList.toggle("users-action-primary", !isSuspension);
      dialog.showModal();
      confirmButton.focus();
    });
  });

  confirmButton?.addEventListener("click", () => {
    if (!pendingForm) {
      return;
    }
    const form = pendingForm;
    pendingForm = null;
    form.dataset.confirmed = "true";
    dialog.close();
    form.requestSubmit();
  });

  cancelButton?.addEventListener("click", () => {
    pendingForm = null;
    dialog?.close();
  });

  dialog?.addEventListener("close", () => {
    pendingForm = null;
  });
})();
