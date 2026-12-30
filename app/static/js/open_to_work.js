(function () {
  "use strict";

  var dialog = document.getElementById("open-to-work-dialog");
  var hiringDialog = document.getElementById("hiring-dialog");
  var form = document.getElementById("open-to-work-form");
  if (!dialog || !form) return;

  var endpoint = dialog.getAttribute("data-preferences-url");
  var optionsUrl = dialog.getAttribute("data-options-url");
  var errorRegion = document.getElementById("open-to-work-error");
  var loadingRegion = document.getElementById("open-to-work-loading");
  var removeButton = dialog.querySelector("[data-open-to-work-remove]");
  var submitButton = form.querySelector('button[type="submit"]');
  var fields = ["job_titles", "locations"];
  var optionTimers = {};

  function showError(message) {
    errorRegion.textContent = message || "";
    errorRegion.hidden = !message;
  }

  function selectedValues(field) {
    var container = dialog.querySelector('[data-open-to-work-values="' + field + '"]');
    return Array.prototype.map.call(container.querySelectorAll("[data-value]"), function (node) {
      return node.getAttribute("data-value");
    });
  }

  function addValue(field, rawValue) {
    var value = (rawValue || "").trim();
    if (!value) return false;
    var values = selectedValues(field);
    if (values.some(function (item) { return item.toLocaleLowerCase() === value.toLocaleLowerCase(); })) {
      return false;
    }
    if (values.length >= 10) {
      showError("Choose no more than 10 items in each list.");
      return false;
    }
    var container = dialog.querySelector('[data-open-to-work-values="' + field + '"]');
    var chip = document.createElement("span");
    chip.className = "nk-career-chip";
    chip.setAttribute("data-value", value);
    var label = document.createElement("span");
    label.textContent = value;
    var remove = document.createElement("button");
    remove.type = "button";
    remove.setAttribute("aria-label", "Remove " + value);
    remove.textContent = "×";
    remove.addEventListener("click", function () {
      chip.remove();
    });
    chip.appendChild(label);
    chip.appendChild(remove);
    container.appendChild(chip);
    showError("");
    return true;
  }

  function setValues(field, values) {
    var container = dialog.querySelector('[data-open-to-work-values="' + field + '"]');
    container.replaceChildren();
    (Array.isArray(values) ? values : []).forEach(function (value) {
      addValue(field, value);
    });
  }

  function setChecked(name, values) {
    var selected = Array.isArray(values) ? values : [values];
    form.querySelectorAll('[name="' + name + '"]').forEach(function (control) {
      control.checked = selected.indexOf(control.value) !== -1;
      var label = control.closest("label");
      if (label) label.classList.toggle("is-selected", control.checked);
    });
  }

  function populate(preferences) {
    form.reset();
    setValues("job_titles", preferences ? preferences.job_titles : []);
    setValues("locations", preferences ? preferences.locations : []);
    setChecked("workplace_preferences", preferences ? preferences.workplace_preferences : []);
    setChecked("employment_types", preferences ? preferences.employment_types : []);
    setChecked("start_date", preferences ? preferences.start_date : "flexible");
    setChecked("visibility", preferences ? preferences.visibility : "private");
    removeButton.hidden = !preferences;
  }

  function readPayload() {
    return {
      job_titles: selectedValues("job_titles"),
      locations: selectedValues("locations"),
      workplace_preferences: Array.prototype.map.call(
        form.querySelectorAll('[name="workplace_preferences"]:checked'),
        function (control) { return control.value; }
      ),
      employment_types: Array.prototype.map.call(
        form.querySelectorAll('[name="employment_types"]:checked'),
        function (control) { return control.value; }
      ),
      start_date: (form.querySelector('[name="start_date"]:checked') || {}).value || "",
      visibility: (form.querySelector('[name="visibility"]:checked') || {}).value || ""
    };
  }

  function requestOptions(field, input, list) {
    if (optionTimers[field]) window.clearTimeout(optionTimers[field]);
    var query = input.value.trim();
    var status = document.getElementById(
      field === "job_titles" ? "open-work-title-status" : "open-work-location-status"
    );
    if (query.length < 2) {
      list.replaceChildren();
      status.textContent = "";
      return;
    }
    optionTimers[field] = window.setTimeout(function () {
      var url = new URL(optionsUrl, window.location.origin);
      url.searchParams.set("field", field);
      url.searchParams.set("q", query);
      fetch(url.toString(), { credentials: "same-origin" })
        .then(function (response) {
          if (!response.ok) throw new Error("Suggestions could not be loaded.");
          return response.json();
        })
        .then(function (body) {
          list.replaceChildren();
          var options = body.options || [];
          options.forEach(function (value) {
            var option = document.createElement("option");
            option.value = value;
            list.appendChild(option);
          });
          status.textContent = options.length
            ? options.length + " suggestion" + (options.length === 1 ? "" : "s") + " available."
            : "No suggestions found. You can still add your own value.";
        })
        .catch(function () {
          list.replaceChildren();
          status.textContent = "Suggestions are unavailable right now. You can still add your own value.";
        });
    }, 220);
  }

  function openPreferences() {
    showError("");
    populate(null);
    dialog.showModal();
    dialog.setAttribute("aria-busy", "true");
    loadingRegion.hidden = false;
    form.querySelectorAll('input:not([type="hidden"]), button:not([data-open-to-work-cancel])').forEach(function (control) {
      control.disabled = true;
    });
    fetch(endpoint, { credentials: "same-origin" })
      .then(function (response) {
        if (!response.ok) throw new Error("Your preferences could not be loaded. Please try again.");
        return response.json();
      })
      .then(function (body) {
        populate(body.preferences || null);
      })
      .catch(function (error) {
        showError(error.message);
      })
      .finally(function () {
        loadingRegion.hidden = true;
        dialog.removeAttribute("aria-busy");
        form.querySelectorAll('input:not([type="hidden"]), button:not([data-open-to-work-cancel])').forEach(function (control) {
          control.disabled = false;
        });
      });
  }

  function openHiring() {
    if (hiringDialog) hiringDialog.showModal();
  }

  document.querySelectorAll("[data-open-to-work-open]").forEach(function (button) {
    button.addEventListener("click", openPreferences);
  });
  document.querySelectorAll("[data-hiring-open]").forEach(function (button) {
    button.addEventListener("click", openHiring);
  });
  document.querySelectorAll("[data-open-to-work-cancel]").forEach(function (button) {
    button.addEventListener("click", function () { dialog.close(); });
  });
  document.querySelectorAll("[data-hiring-cancel]").forEach(function (button) {
    button.addEventListener("click", function () {
      if (hiringDialog) hiringDialog.close();
    });
  });

  fields.forEach(function (field) {
    var input = dialog.querySelector('[data-open-to-work-add="' + field + '"]');
    var textInput = field === "job_titles"
      ? document.getElementById("open-work-title-input")
      : document.getElementById("open-work-location-input");
    var list = field === "job_titles"
      ? document.getElementById("open-work-title-options")
      : document.getElementById("open-work-location-options");
    input.addEventListener("click", function () {
      if (addValue(field, textInput.value)) textInput.value = "";
      textInput.focus();
    });
    textInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        if (addValue(field, textInput.value)) textInput.value = "";
      }
    });
    textInput.addEventListener("input", function () {
      requestOptions(field, textInput, list);
    });
  });

  form.querySelectorAll(".nk-career-choice input, .nk-career-visibility-option input").forEach(function (control) {
    control.addEventListener("change", function () {
      var label = control.closest("label");
      if (label) label.classList.toggle("is-selected", control.checked);
    });
  });

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    showError("");
    submitButton.disabled = true;
    submitButton.textContent = "Saving…";
    fetch(endpoint, {
      method: "PUT",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": form.querySelector('[name="csrf_token"]').value
      },
      body: JSON.stringify(readPayload())
    })
      .then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (body) {
          if (!response.ok) throw new Error(body.error && body.error.message ? body.error.message : "Preferences could not be saved.");
          return body;
        });
      })
      .then(function () {
        dialog.close();
        window.location.reload();
      })
      .catch(function (error) {
        showError(error.message);
      })
      .finally(function () {
        submitButton.disabled = false;
        submitButton.textContent = "Save";
      });
  });

  removeButton.addEventListener("click", function () {
    if (!window.confirm("Remove your Open to Work preferences?")) return;
    removeButton.disabled = true;
    fetch(endpoint, {
      method: "DELETE",
      credentials: "same-origin",
      headers: { "X-CSRFToken": form.querySelector('[name="csrf_token"]').value }
    })
      .then(function (response) {
        if (!response.ok) throw new Error("Preferences could not be removed. Please try again.");
        dialog.close();
        window.location.reload();
      })
      .catch(function (error) {
        showError(error.message);
      })
      .finally(function () {
        removeButton.disabled = false;
      });
  });
})();
