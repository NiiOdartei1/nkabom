(function () {
  "use strict";

  document.querySelectorAll("form[data-following-action][data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var message = form.getAttribute("data-confirm");
      if (message && !window.confirm(message)) {
        event.preventDefault();
      }
    });
  });

  var search = document.getElementById("following-search");
  var cards = Array.prototype.slice.call(
    document.querySelectorAll("[data-following-card]")
  );
  if (!search || cards.length === 0) return;

  var searchContainer = search.closest(".nk-followers-search");
  var status = document.getElementById("following-search-status");
  var emptyState = document.getElementById("following-search-empty");
  if (searchContainer) searchContainer.hidden = false;
  search.hidden = false;

  search.addEventListener("input", function () {
    var query = search.value.trim().toLocaleLowerCase();
    var visibleCount = 0;

    cards.forEach(function (card) {
      var matches = (card.dataset.search || "").toLocaleLowerCase().includes(query);
      card.hidden = !matches;
      if (matches) visibleCount += 1;
    });

    if (status) {
      status.textContent = visibleCount + " of " + cards.length + " followed professionals shown.";
    }
    if (emptyState) emptyState.hidden = visibleCount !== 0;
  });
})();
