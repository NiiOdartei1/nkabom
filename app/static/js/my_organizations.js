(() => {
  const form = document.querySelector("[data-organization-search-form]");
  const input = document.querySelector("[data-organization-search]");
  const clearButton = document.querySelector("[data-organization-search-clear]");
  const resetButton = document.querySelector("[data-organization-search-reset]");
  const cards = Array.from(document.querySelectorAll("[data-organization-card]"));
  const noResults = document.querySelector("[data-organization-no-results]");
  const status = document.getElementById("my-organization-search-status");

  if (!form || !input || !noResults || !status || cards.length === 0) {
    return;
  }

  const normalize = (value) =>
    value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase();

  const filterCards = () => {
    const query = normalize(input.value.trim());
    let visibleCount = 0;

    cards.forEach((card) => {
      const matches = normalize(card.dataset.search || "").includes(query);
      card.hidden = !matches;
      if (matches) {
        visibleCount += 1;
      }
    });

    noResults.hidden = visibleCount > 0;
    clearButton.hidden = query.length === 0;
    status.textContent = `Showing ${visibleCount} of ${cards.length} organizations`;
  };

  form.hidden = false;
  form.addEventListener("submit", (event) => event.preventDefault());
  input.addEventListener("input", filterCards);
  clearButton.addEventListener("click", () => {
    input.value = "";
    filterCards();
    input.focus();
  });
  resetButton.addEventListener("click", () => {
    input.value = "";
    filterCards();
    input.focus();
  });
})();
