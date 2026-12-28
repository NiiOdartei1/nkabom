(() => {
  const form = document.querySelector(".nk-organizations-filters");
  const search = document.querySelector("#organization-query");
  const clearSearch = document.querySelector("[data-clear-search]");

  if (!form || !search || !clearSearch) return;

  const updateClearButton = () => {
    clearSearch.hidden = search.value.length === 0;
  };

  search.addEventListener("input", updateClearButton);
  clearSearch.addEventListener("click", () => {
    search.value = "";
    updateClearButton();
    if (typeof form.requestSubmit === "function") {
      form.requestSubmit();
    } else {
      form.submit();
    }
  });

  updateClearButton();
})();
