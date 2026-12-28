(function () {
  "use strict";

  var form = document.getElementById("certification-form");
  if (!form) return;

  form.addEventListener("submit", function () {
    var submit = document.getElementById("certification-submit");
    if (submit && form.checkValidity()) {
      submit.disabled = true;
      submit.textContent = "Saving certification...";
    }
  });
})();
