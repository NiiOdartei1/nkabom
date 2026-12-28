(function () {
  "use strict";

  var currentRole = document.getElementById("currently_working");
  var endDateWrap = document.getElementById("employment-end-date-wrap");
  var form = document.getElementById("employment-form");

  if (currentRole && endDateWrap) {
    var updateEndDateVisibility = function () {
      endDateWrap.hidden = currentRole.checked;
    };

    currentRole.addEventListener("change", updateEndDateVisibility);
    updateEndDateVisibility();
  }

  if (form) {
    form.addEventListener("submit", function () {
      var submit = document.getElementById("employment-submit");
      if (submit && form.checkValidity()) {
        submit.disabled = true;
        submit.textContent = "Saving experience...";
      }
    });
  }

  document.querySelectorAll("form[data-confirm]").forEach(function (deleteForm) {
    deleteForm.addEventListener("submit", function (event) {
      if (!window.confirm(deleteForm.getAttribute("data-confirm"))) {
        event.preventDefault();
      }
    });
  });
})();
