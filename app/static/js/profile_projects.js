(function () {
  "use strict";

  var form = document.getElementById("project-form");
  if (!form) return;

  form.addEventListener("submit", function () {
    var submit = document.getElementById("project-submit");
    if (submit && form.checkValidity()) {
      submit.disabled = true;
      submit.textContent = "Saving project...";
    }
  });
})();
