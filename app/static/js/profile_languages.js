(function () {
  "use strict";

  var form = document.getElementById("language-form");
  if (!form) return;

  form.addEventListener("submit", function () {
    var submit = document.getElementById("language-submit");
    if (submit && form.checkValidity()) {
      submit.disabled = true;
      submit.textContent = "Saving language...";
    }
  });
})();
