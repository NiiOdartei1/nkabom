/* Progressive enhancement for Nkabom's authenticated /feed workspace. */
(function () {
  "use strict";

  // Inline post composer toggle & media picker integration
  var composerForm = document.getElementById("feed-composer-form");
  var composerTextarea = document.getElementById("feed-composer-content");
  var composerMedia = document.getElementById("feed-composer-media");
  var composerFileChip = document.getElementById("feed-composer-file-chip");
  var composerFileName = document.getElementById("feed-composer-file-name");
  var composerFileClear = document.getElementById("feed-composer-file-clear");

  function openComposer(focusTarget) {
    if (!composerForm) return;
    composerForm.hidden = false;
    if (focusTarget === "photo" && composerMedia) {
      composerMedia.setAttribute("accept", "image/jpeg,image/png,image/webp");
      composerMedia.click();
    } else if (focusTarget === "video" && composerMedia) {
      composerMedia.setAttribute("accept", "video/mp4,video/webm");
      composerMedia.click();
    } else if (composerTextarea) {
      composerTextarea.focus();
    }
  }

  document.querySelectorAll("[data-feed-open-composer]").forEach(function (trigger) {
    trigger.addEventListener("click", function (event) {
      if (!composerForm) return;
      event.preventDefault();
      openComposer(trigger.getAttribute("data-feed-open-composer"));
    });
  });

  var composerCancel = document.querySelector("[data-feed-close-composer]");
  if (composerCancel && composerForm) {
    composerCancel.addEventListener("click", function () {
      composerForm.hidden = true;
    });
  }

  function updateFileChip() {
    if (!composerMedia || !composerFileChip || !composerFileName) return;
    if (composerMedia.files && composerMedia.files.length > 0) {
      composerFileName.textContent = composerMedia.files[0].name;
      composerFileChip.hidden = false;
    } else {
      composerFileName.textContent = "";
      composerFileChip.hidden = true;
    }
  }

  if (composerMedia) {
    composerMedia.addEventListener("change", updateFileChip);
  }

  if (composerFileClear && composerMedia) {
    composerFileClear.addEventListener("click", function () {
      composerMedia.value = "";
      updateFileChip();
    });
  }

  if (composerForm) {
    composerForm.addEventListener("submit", function () {
      var submitBtn = composerForm.querySelector('button[type="submit"]');
      if (submitBtn && composerForm.checkValidity()) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Publishing...";
      }
    });
  }

  // Toggle inline panels (comment, repost, report) inside each post card
  document.querySelectorAll("[data-feed-toggle]").forEach(function (trigger) {
    trigger.addEventListener("click", function (event) {
      var targetId = trigger.getAttribute("data-feed-toggle");
      var target = document.getElementById(targetId);
      if (!target) return;
      event.preventDefault();

      var card = trigger.closest(".nk-post-card");
      var opening = target.hidden;
      if (card) {
        card.querySelectorAll(".nk-inline-panel").forEach(function (panel) {
          if (panel !== target) panel.hidden = true;
        });
      }
      target.hidden = !opening;
      if (opening) {
        var input = target.querySelector("textarea, input:not([type=hidden]), select");
        if (input) input.focus();
      }
    });
  });

  // Cancel buttons for inline panels
  document.querySelectorAll("[data-feed-dismiss]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var target = btn.closest(".nk-inline-panel");
      if (target) target.hidden = true;
    });
  });

  // Confirm destructive post deletions
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var message = form.getAttribute("data-confirm");
      if (message && !window.confirm(message)) {
        event.preventDefault();
      }
    });
  });

  // Copy link action inside post options menu
  document.querySelectorAll("[data-copy-link]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var url = new URL(btn.getAttribute("data-copy-link"), window.location.origin).href;
      var label = btn.querySelector("span") || btn;
      var original = label.textContent;
      var showFeedback = function (text) {
        label.textContent = text;
        window.setTimeout(function () {
          label.textContent = original;
        }, 1800);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(
          function () {
            showFeedback("Link copied");
          },
          function () {
            showFeedback("Copy unavailable");
          }
        );
      } else {
        showFeedback("Copy unavailable");
      }
    });
  });
})();
