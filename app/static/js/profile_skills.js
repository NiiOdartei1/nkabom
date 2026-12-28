/* Progressive enhancement for Nkabom's skills management page (/profiles/me/skills). */
(function () {
  "use strict";

  var nameInput = document.getElementById("name");
  var addSkillForm = document.getElementById("add-skill-form");

  // Jump-to-form button in page header
  document.querySelectorAll("[data-focus-skill]").forEach(function (btn) {
    btn.addEventListener("click", function (event) {
      if (!nameInput) return;
      event.preventDefault();
      nameInput.scrollIntoView({ behavior: "smooth", block: "center" });
      window.setTimeout(function () {
        nameInput.focus();
      }, 220);
    });
  });

  // Example skill suggestion chips populate the input cleanly (never auto-submit)
  document.querySelectorAll("[data-skill-example]").forEach(function (chip) {
    chip.addEventListener("click", function () {
      if (!nameInput) return;
      nameInput.value = chip.getAttribute("data-skill-example") || "";
      nameInput.focus();
    });
  });

  // Disable submit button briefly to prevent accidental duplicate POSTs
  if (addSkillForm) {
    addSkillForm.addEventListener("submit", function () {
      var submitBtn = document.getElementById("add-skill-submit");
      if (submitBtn && addSkillForm.checkValidity()) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Adding skill...";
      }
    });
  }

  // Confirmation before removing a skill
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var message = form.getAttribute("data-confirm");
      if (message && !window.confirm(message)) {
        event.preventDefault();
      }
    });
  });
})();
