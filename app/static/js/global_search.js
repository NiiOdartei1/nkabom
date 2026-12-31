(() => {
  const forms = document.querySelectorAll("[data-global-search-form]");
  if (!forms.length) return;

  const labels = {
    person: "PE",
    job: "JB",
    company: "CO",
    skill: "SK",
  };

  forms.forEach((form) => {
    const input = form.querySelector("[data-global-search-input]");
    const popover = form.querySelector("[data-global-search-popover]");
    const listbox = form.querySelector("[data-global-search-suggestions]");
    const status = form.querySelector("[data-global-search-status]");
    const loading = form.querySelector("[data-global-search-loading]");
    const clear = form.querySelector("[data-global-search-clear]");
    const seeAll = form.querySelector("[data-global-search-all]");
    let timer = null;
    let controller = null;
    let activeIndex = -1;

    const close = () => {
      if (timer) window.clearTimeout(timer);
      timer = null;
      if (controller) controller.abort();
      controller = null;
      setLoading(false);
      popover.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      listbox.replaceChildren();
      status.hidden = true;
      seeAll.hidden = true;
      activeIndex = -1;
    };

    const setStatus = (message, isError = false) => {
      status.textContent = message;
      status.hidden = !message;
      status.classList.toggle("is-error", isError);
      popover.hidden = !message && !listbox.childElementCount;
      input.setAttribute("aria-expanded", String(!popover.hidden));
    };

    const setLoading = (isLoading) => {
      loading.hidden = !isLoading;
      input.setAttribute("aria-busy", String(isLoading));
      clear.hidden = isLoading || !input.value;
    };

    const selectOption = (index) => {
      const options = listbox.querySelectorAll("[role='option']");
      if (!options.length) return;
      activeIndex = (index + options.length) % options.length;
      options.forEach((option, optionIndex) => {
        option.setAttribute("aria-selected", String(optionIndex === activeIndex));
      });
      input.setAttribute("aria-activedescendant", options[activeIndex].id);
      options[activeIndex].scrollIntoView({ block: "nearest" });
    };

    const showSuggestions = (items) => {
      listbox.replaceChildren();
      activeIndex = -1;
      items.forEach((item, index) => {
        const option = document.createElement("a");
        option.className = "nk-global-search-option";
        option.href = item.url;
        option.id = `nk-global-search-option-${index}`;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", "false");

        const kind = document.createElement("span");
        kind.className = "nk-global-search-option-kind";
        kind.setAttribute("aria-hidden", "true");
        kind.textContent = labels[item.type] || "GO";

        const copy = document.createElement("span");
        copy.className = "nk-global-search-option-copy";
        const title = document.createElement("span");
        title.className = "nk-global-search-option-title";
        title.textContent = item.title;
        copy.append(title);
        if (item.subtitle) {
          const subtitle = document.createElement("span");
          subtitle.className = "nk-global-search-option-subtitle";
          subtitle.textContent = item.subtitle;
          copy.append(subtitle);
        }
        option.append(kind, copy);
        listbox.append(option);
      });
      status.hidden = true;
      seeAll.hidden = false;
      popover.hidden = false;
      input.setAttribute("aria-expanded", "true");
    };

    const loadSuggestions = async (term) => {
      if (controller) controller.abort();
      controller = new AbortController();
      const requestController = controller;
      setLoading(true);
      listbox.replaceChildren();
      seeAll.hidden = true;
      setStatus("Loading suggestions…");
      try {
        const endpoint = new URL(form.dataset.suggestionsUrl, window.location.origin);
        endpoint.searchParams.set("q", term);
        const response = await fetch(endpoint, {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
          signal: requestController.signal,
        });
        let payload;
        try {
          payload = await response.json();
        } catch {
          throw new Error("Suggestions could not be loaded. Please try again.");
        }
        if (!response.ok) {
          throw new Error(
            (payload && payload.error && payload.error.message)
              || "Suggestions could not be loaded.",
          );
        }
        if (!payload || !Array.isArray(payload.suggestions)) {
          throw new Error("Suggestions could not be loaded.");
        }
        if (input.value.trim() !== term) return;
        if (payload.suggestions.length) {
          showSuggestions(payload.suggestions);
        } else {
          setStatus("No suggestions found. Press Enter to view search results.");
          seeAll.hidden = false;
        }
      } catch (error) {
        if (error.name === "AbortError") return;
        setStatus(
          error.message || "Suggestions could not be loaded. Press Enter to search.",
          true,
        );
        seeAll.hidden = false;
      } finally {
        if (controller === requestController) setLoading(false);
      }
    };

    input.addEventListener("input", () => {
      if (timer) window.clearTimeout(timer);
      if (controller) controller.abort();
      controller = null;
      const term = input.value.trim();
      if (!term) {
        setLoading(false);
        close();
        return;
      }
      listbox.replaceChildren();
      seeAll.hidden = true;
      activeIndex = -1;
      setLoading(true);
      setStatus("Loading suggestions…");
      timer = window.setTimeout(() => loadSuggestions(term), 300);
    });

    input.addEventListener("keydown", (event) => {
      const options = listbox.querySelectorAll("[role='option']");
      if (event.key === "ArrowDown" && options.length) {
        event.preventDefault();
        selectOption(activeIndex + 1);
      } else if (event.key === "ArrowUp" && options.length) {
        event.preventDefault();
        selectOption(activeIndex < 0 ? options.length - 1 : activeIndex - 1);
      } else if (event.key === "Enter" && activeIndex >= 0 && options[activeIndex]) {
        event.preventDefault();
        window.location.assign(options[activeIndex].href);
      } else if (event.key === "Escape") {
        close();
      }
    });

    clear.addEventListener("click", () => {
      if (timer) window.clearTimeout(timer);
      if (controller) controller.abort();
      controller = null;
      input.value = "";
      clear.hidden = true;
      setLoading(false);
      close();
      input.focus();
    });

    form.addEventListener("submit", (event) => {
      if (!input.value.trim()) {
        event.preventDefault();
        input.focus();
      }
    });

    document.addEventListener("pointerdown", (event) => {
      if (!form.contains(event.target)) close();
    });

    input.addEventListener("focus", () => {
      clear.hidden = !input.value;
    });
  });
})();
