(function () {
  "use strict";

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var message = form.getAttribute("data-confirm");
      if (message && !window.confirm(message)) {
        event.preventDefault();
      }
    });
  });

  var search = document.getElementById("connection-search");
  var cards = Array.prototype.slice.call(
    document.querySelectorAll("[data-connection-card]")
  );
  if (!search || cards.length === 0) return;

  var status = document.getElementById("connection-search-status");
  var emptyState = document.getElementById("connection-search-empty");
  search.hidden = false;

  search.addEventListener("input", function () {
    var query = search.value.trim().toLocaleLowerCase();
    var visibleCount = 0;

    cards.forEach(function (card) {
      var matches = card.dataset.search.toLocaleLowerCase().includes(query);
      card.hidden = !matches;
      if (matches) visibleCount += 1;
    });

    if (status) {
      status.textContent =
        visibleCount + " of " + cards.length + " connections shown.";
    }
    if (emptyState) emptyState.hidden = visibleCount !== 0;
  });
})();
