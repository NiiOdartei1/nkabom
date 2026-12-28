document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("message-form");
  if (form) {
    const status = document.getElementById("message-status");
    const error = document.getElementById("message-error");
    const textarea = form.querySelector("textarea[name='body']");
    const button = form.querySelector('button[type="submit"]');
    let submitting = false;

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (submitting || !form.reportValidity()) return;
      submitting = true;
      button.disabled = true;
      status.textContent = "Sending message...";
      error.hidden = true;
      error.textContent = "";
      textarea.removeAttribute("aria-invalid");

      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          credentials: "same-origin",
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        const destination = new URL(response.url, window.location.href);
        if (
          response.ok &&
          response.redirected &&
          destination.origin === window.location.origin &&
          destination.pathname === window.location.pathname
        ) {
          window.location.assign(destination.href);
          return;
        }

        const responseDocument = new DOMParser().parseFromString(
          await response.text(),
          "text/html",
        );
        const serverError =
          responseDocument.getElementById("message-error")?.textContent.trim() ||
          responseDocument.querySelector(".alert-danger")?.textContent.trim();
        error.textContent =
          serverError ||
          (destination.pathname.endsWith("/login")
            ? "Your session has ended. Sign in again before sending this message."
            : "Your message could not be sent. Please try again.");
      } catch {
        error.textContent =
          "We could not confirm that your message was sent. Your draft is still here; try again.";
      }

      error.hidden = false;
      textarea.setAttribute("aria-invalid", "true");
      status.textContent = "";
      button.disabled = false;
      submitting = false;
    });
  }

  const search = document.querySelector("[data-inbox-search]");
  const entries = Array.from(document.querySelectorAll("[data-conversation-entry]"));
  const noResults = document.querySelector("[data-search-empty]");
  const resultsCount = document.querySelector("[data-search-results-count]");

  if (search && entries.length) {
    const updateConversationSearch = () => {
      const query = search.value.trim().toLocaleLowerCase();
      let visible = 0;
      entries.forEach((entry) => {
        const matches = !query || entry.dataset.searchName.includes(query);
        entry.hidden = !matches;
        if (matches) visible += 1;
      });
      if (noResults) noResults.hidden = visible > 0;
      if (resultsCount) {
        resultsCount.textContent = query
          ? `Showing ${visible} of ${entries.length} conversations on this page.`
          : "";
      }
    };

    search.addEventListener("input", updateConversationSearch);
    updateConversationSearch();
  }

  document.querySelectorAll("[data-message-archive-form]").forEach((archiveForm) => {
    archiveForm.addEventListener("submit", (event) => {
      const participant = archiveForm.dataset.participantName || "this conversation";
      if (!window.confirm(`Archive your conversation with ${participant}?`)) {
        event.preventDefault();
        return;
      }
      const button = archiveForm.querySelector('button[type="submit"]');
      if (button) {
        button.disabled = true;
        button.textContent = "Archiving…";
      }
    });
  });

  document.querySelectorAll("[data-message-restore-form]").forEach((restoreForm) => {
    restoreForm.addEventListener("submit", (event) => {
      if (!window.confirm("Move this conversation back to your inbox?")) {
        event.preventDefault();
        return;
      }
      const button = restoreForm.querySelector('button[type="submit"]');
      if (button) {
        button.disabled = true;
        button.textContent = "Restoring…";
      }
    });
  });
});
