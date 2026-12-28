/* Progressive enhancement for Nkabom's profile editor (/profiles/me/edit). */
(function () {
  "use strict";

  var form = document.getElementById("profile-edit-form");
  var isDirty = false;
  var isSubmitting = false;

  if (form) {
    form.addEventListener("input", function () {
      isDirty = true;
    });
    form.addEventListener("change", function () {
      isDirty = true;
    });
    form.addEventListener("submit", function () {
      isSubmitting = true;
      var submitBtn = document.getElementById("profile-save-btn");
      if (submitBtn && form.checkValidity()) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Saving changes...";
      }
    });

    window.addEventListener("beforeunload", function (event) {
      if (isDirty && !isSubmitting) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
  }

  // Clear dirty warning when submitting external photo removal forms
  document.querySelectorAll("form[data-photo-remove-form]").forEach(function (removeForm) {
    removeForm.addEventListener("submit", function (event) {
      var message = removeForm.getAttribute("data-confirm");
      if (message && !window.confirm(message)) {
        event.preventDefault();
        return;
      }
      isSubmitting = true;
    });
  });

  // Live character counter for About summary
  var aboutInput = document.getElementById("about");
  var aboutCounter = document.getElementById("about-char-counter");
  if (aboutInput && aboutCounter) {
    var maxLen = parseInt(aboutInput.getAttribute("maxlength") || "5000", 10);
    var updateCounter = function () {
      var len = aboutInput.value.length;
      aboutCounter.textContent = len + " / " + maxLen;
      aboutCounter.classList.toggle("is-near-limit", len > maxLen * 0.9);
    };
    updateCounter();
    aboutInput.addEventListener("input", updateCounter);
  }

  // Live image preview before submission
  var MAX_BYTES = 5 * 1024 * 1024;
  var ALLOWED_TYPES = ["image/jpeg", "image/png", "image/webp"];

  function bindImagePreview(inputId, previewId, fallbackId, errorId) {
    var input = document.getElementById(inputId);
    var preview = document.getElementById(previewId);
    var fallback = document.getElementById(fallbackId);
    var errorBox = document.getElementById(errorId);
    if (!input || !preview) return;

    var currentObjectUrl = null;
    input.addEventListener("change", function () {
      if (errorBox) {
        errorBox.textContent = "";
        errorBox.hidden = true;
      }
      if (!input.files || input.files.length === 0) return;
      var file = input.files[0];

      if (ALLOWED_TYPES.indexOf(file.type) === -1) {
        if (errorBox) {
          errorBox.textContent = "Please choose a JPEG, PNG, or WebP image.";
          errorBox.hidden = false;
        }
        return;
      }
      if (file.size > MAX_BYTES) {
        if (errorBox) {
          errorBox.textContent = "This image exceeds the 5 MB upload limit.";
          errorBox.hidden = false;
        }
        return;
      }

      if (currentObjectUrl) {
        URL.revokeObjectURL(currentObjectUrl);
      }
      currentObjectUrl = URL.createObjectURL(file);
      preview.src = currentObjectUrl;
      preview.hidden = false;
      if (fallback) fallback.hidden = true;
    });
  }

  bindImagePreview(
    "profile_photo",
    "profile-photo-preview",
    "profile-photo-fallback",
    "profile-photo-hint-error"
  );
  bindImagePreview(
    "cover_photo",
    "cover-photo-preview",
    "cover-photo-fallback",
    "cover-photo-hint-error"
  );
})();
