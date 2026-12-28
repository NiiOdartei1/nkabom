(() => {
  const root = document.querySelector(".nk-org-members");
  if (!root) return;

  const searchForm = root.querySelector("[data-member-search-form]");
  const search = root.querySelector("[data-member-search]");
  const cards = [...root.querySelectorAll("[data-member-card]")];
  const resultCount = root.querySelector("[data-member-results]");
  const noResults = root.querySelector("[data-member-no-results]");

  const updateResults = () => {
    const query = search.value.trim().toLocaleLowerCase();
    let visible = 0;

    cards.forEach((card) => {
      const matches = card.dataset.search.includes(query);
      card.hidden = !matches;
      if (matches) visible += 1;
    });

    if (resultCount) {
      const total = Number(resultCount.dataset.total);
      resultCount.textContent = query
        ? `Showing ${visible} of ${total} members`
        : `Showing ${total} ${total === 1 ? "member" : "members"}`;
    }
    if (noResults) noResults.hidden = visible !== 0;
  };

  if (search) search.addEventListener("input", updateResults);
  if (searchForm) {
    searchForm.addEventListener("submit", (event) => {
      event.preventDefault();
      updateResults();
    });
  }

  root.querySelectorAll("[data-avatar-image]").forEach((image) => {
    image.addEventListener("error", () => {
      image.hidden = true;
      const fallback = image.parentElement.querySelector("[data-avatar-fallback]");
      if (fallback) fallback.hidden = false;
    }, {once: true});
  });

  root.querySelectorAll("[data-member-remove-form]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });
})();
