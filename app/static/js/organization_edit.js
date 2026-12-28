(() => {
  const form = document.querySelector("[data-organization-edit-form]");
  if (!form) return;

  const unsavedNote = document.querySelector("[data-unsaved-note]");
  const navigationLinks = Array.from(
    document.querySelectorAll(".nk-org-edit-nav a[href^='#']")
  );
  let dirty = false;

  const updateDirtyState = () => {
    dirty = true;
    if (unsavedNote) unsavedNote.hidden = false;
  };

  form.addEventListener("input", updateDirtyState);
  form.addEventListener("change", updateDirtyState);
  form.addEventListener("submit", () => {
    dirty = false;
  });

  window.addEventListener("beforeunload", (event) => {
    if (!dirty) return;
    event.preventDefault();
    event.returnValue = "";
  });

  const previewUrls = new Map();
  document.querySelectorAll("[data-image-input]").forEach((input) => {
    const slot = input.dataset.imageInput;
    const preview = document.querySelector(`[data-image-preview="${slot}"]`);
    if (!preview) return;

    const originalSource = preview.getAttribute("src");
    const placeholder = slot === "logo"
      ? document.querySelector(".nk-org-image-fallback")
      : document.querySelector("[data-cover-placeholder]");

    input.addEventListener("change", () => {
      const file = input.files && input.files[0];
      const previousUrl = previewUrls.get(slot);
      if (previousUrl) URL.revokeObjectURL(previousUrl);

      if (!file) {
        if (originalSource) {
          preview.src = originalSource;
          preview.hidden = false;
        } else {
          preview.removeAttribute("src");
          preview.hidden = true;
        }
        if (placeholder) placeholder.hidden = Boolean(originalSource);
        return;
      }

      const objectUrl = URL.createObjectURL(file);
      previewUrls.set(slot, objectUrl);
      preview.src = objectUrl;
      preview.hidden = false;
      if (placeholder) placeholder.hidden = true;
    });
  });

  const setCurrentNavigation = (hash) => {
    navigationLinks.forEach((link) => {
      if (link.getAttribute("href") === hash) {
        link.setAttribute("aria-current", "location");
      } else {
        link.removeAttribute("aria-current");
      }
    });
  };

  navigationLinks.forEach((link) => {
    link.addEventListener("click", () => {
      setCurrentNavigation(link.getAttribute("href"));
    });
  });

  if ("IntersectionObserver" in window) {
    const sections = navigationLinks
      .map((link) => document.querySelector(link.getAttribute("href")))
      .filter(Boolean);
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((first, second) => second.intersectionRatio - first.intersectionRatio)[0];
        if (visible) setCurrentNavigation(`#${visible.target.id}`);
      },
      { rootMargin: "-15% 0px -70% 0px", threshold: [0, 0.2, 0.5] }
    );
    sections.forEach((section) => observer.observe(section));
  }
})();
