document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll("[data-org-application-status-form]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var select = form.querySelector("select[name='status']");
      var button = form.querySelector("button[type='submit']");

      if (!select || !select.value || !button) {
        event.preventDefault();
        return;
      }

      var selectedOption = select.options[select.selectedIndex];
      var nextStatus = selectedOption ? selectedOption.textContent.trim() : "";
      var consequentialStatuses = ["Offered", "Hired", "Rejected"];

      if (consequentialStatuses.indexOf(nextStatus) !== -1) {
        var applicant = form.getAttribute("data-applicant-name") || "this applicant";
        if (!window.confirm("Move " + applicant + " to " + nextStatus + "? This will update the application status.")) {
          event.preventDefault();
          return;
        }
      }

      button.disabled = true;
      button.textContent = "Updating…";
    });
  });
});
