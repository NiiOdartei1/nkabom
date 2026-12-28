(() => {
  const toggle = document.querySelector("[data-dashboard-nav-toggle]");
  const links = document.getElementById("organization-dashboard-links");

  if (!toggle || !links) {
    return;
  }

  const setExpanded = (expanded) => {
    toggle.setAttribute("aria-expanded", String(expanded));
    links.classList.toggle("is-collapsed", !expanded);
  };

  toggle.hidden = false;
  setExpanded(false);
  toggle.addEventListener("click", () => {
    setExpanded(toggle.getAttribute("aria-expanded") !== "true");
  });
  links.addEventListener("click", (event) => {
    if (event.target.closest("a")) {
      setExpanded(false);
    }
  });
})();
