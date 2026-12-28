(() => {
  const searchForm = document.querySelector("[data-people-search-form]");
  if (searchForm) {
    searchForm.addEventListener("submit", () => {
      const button = searchForm.querySelector('button[type="submit"]');
      const status = searchForm.querySelector("[data-search-status]");
      if (button) {
        button.disabled = true;
        button.textContent = "Searching...";
      }
      if (status) {
        status.textContent = "Searching public profiles...";
      }
    });
  }

  document.querySelectorAll("[data-person-action]").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector('button[type="submit"]');
      if (button) {
        button.disabled = true;
        button.textContent = form.dataset.pendingLabel || "Working...";
      }
    });
  });
})();
