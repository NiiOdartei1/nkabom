/* Minimal progressive enhancement for Nkabom profile pages. */
(function () {
  "use strict";

  // Expand / collapse long About summaries
  var aboutText = document.getElementById("profile-about-text");
  var aboutToggle = document.getElementById("profile-about-toggle");
  if (aboutText && aboutToggle) {
    aboutText.classList.add("is-collapsed");
    aboutToggle.hidden = false;
    aboutToggle.setAttribute("aria-expanded", "false");
    aboutToggle.addEventListener("click", function () {
      var expanded = !aboutText.classList.contains("is-collapsed");
      aboutText.classList.toggle("is-collapsed", expanded);
      aboutToggle.setAttribute("aria-expanded", String(!expanded));
      aboutToggle.textContent = expanded ? "Read more" : "Show less";
    });
  }

  // Share profile copy-link control
  document.querySelectorAll("[data-share-profile]").forEach(function (button) {
    button.addEventListener("click", function () {
      var url = new URL(button.getAttribute("data-share-profile"), window.location.origin).href;
      var label = button.querySelector("span") || button;
      var original = label.textContent;
      var notify = function (text) {
        label.textContent = text;
        window.setTimeout(function () {
          label.textContent = original;
        }, 1800);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(
          function () {
            notify("Link copied");
          },
          function () {
            notify("Copy unavailable");
          }
        );
      } else {
        notify("Copy unavailable");
      }
    });
  });

  // Confirm blocking another user
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var message = form.getAttribute("data-confirm");
      if (message && !window.confirm(message)) {
        event.preventDefault();
      }
    });
  });

  // Toggle inline panels (e.g., report profile form)
  document.querySelectorAll("[data-profile-toggle]").forEach(function (trigger) {
    trigger.addEventListener("click", function () {
      var target = document.getElementById(trigger.getAttribute("data-profile-toggle"));
      if (!target) return;
      target.hidden = !target.hidden;
      if (!target.hidden) {
        var field = target.querySelector("select, input:not([type=hidden]), textarea");
        if (field) field.focus();
      }
    });
  });

  document.querySelectorAll("[data-profile-dismiss]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var target = btn.closest(".nk-profile-report-panel");
      if (target) target.hidden = true;
    });
  });
})();
