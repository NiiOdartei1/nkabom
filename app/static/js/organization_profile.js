(() => {
  const description = document.querySelector("[data-profile-description]");
  if (!description || description.textContent.trim().length < 700) return;

  description.id = "organization-profile-description";
  description.classList.add("is-collapsed");

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "nk-organization-description-toggle";
  toggle.textContent = "Show more";
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-controls", description.id);
  description.after(toggle);

  toggle.addEventListener("click", () => {
    const expanded = toggle.getAttribute("aria-expanded") !== "true";
    description.classList.toggle("is-collapsed", !expanded);
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.textContent = expanded ? "Show less" : "Show more";
  });
})();
