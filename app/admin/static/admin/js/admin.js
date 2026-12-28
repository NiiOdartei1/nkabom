(() => {
  const toggle = document.querySelector("[data-admin-sidebar-toggle]");
  const sidebar = document.getElementById("admin-sidebar");
  const backdrop = document.querySelector("[data-admin-sidebar-backdrop]");

  if (!toggle || !sidebar || !backdrop) {
    return;
  }

  document.body.classList.add("admin-js");
  const mobileViewport = window.matchMedia("(max-width: 767.98px)");

  const setCollapsed = (collapsed) => {
    document.body.classList.toggle("admin-sidebar-collapsed", collapsed);
    backdrop.classList.toggle("is-visible", !collapsed && mobileViewport.matches);
    toggle.setAttribute("aria-expanded", String(!collapsed));
    toggle.setAttribute(
      "aria-label",
      collapsed ? "Expand administration sidebar" : "Collapse administration sidebar",
    );
  };

  setCollapsed(mobileViewport.matches);

  toggle.addEventListener("click", () => {
    setCollapsed(!document.body.classList.contains("admin-sidebar-collapsed"));
  });
  backdrop.addEventListener("click", () => setCollapsed(true));
  sidebar.addEventListener("click", (event) => {
    if (mobileViewport.matches && event.target.closest("a")) {
      setCollapsed(true);
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !document.body.classList.contains("admin-sidebar-collapsed")) {
      setCollapsed(true);
    }
  });
  mobileViewport.addEventListener("change", (event) => {
    setCollapsed(event.matches);
  });
})();
