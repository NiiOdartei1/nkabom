(() => {
  const form = document.getElementById("application-form");
  if (!form) return;

  const fields = document.getElementById("application-fields");
  const review = document.getElementById("application-review");
  const reviewDetails = document.getElementById("application-review-details");
  const reviewButton = document.getElementById("review-application");
  const submitButton = document.getElementById("submit-application");
  const editButton = document.getElementById("edit-application");
  const maxFileBytes = Number(form.dataset.maxFileBytes);
  let finalSubmission = false;

  const formatSize = (size) => {
    if (size < 1024) return `${size} B`;
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(0)} KB`;
    return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  };

  const renderFileSelection = (input) => {
    const list = form.querySelector(`[data-selected-files-for="${input.id}"]`);
    if (!list) return;
    list.replaceChildren();

    Array.from(input.files).forEach((file) => {
      const item = document.createElement("li");
      const name = document.createElement("span");
      const size = document.createElement("span");
      name.textContent = file.name;
      size.className = "nk-file-size";
      size.textContent = file.size > maxFileBytes
        ? `${formatSize(file.size)} · exceeds the ${formatSize(maxFileBytes)} limit`
        : formatSize(file.size);
      if (file.size > maxFileBytes) size.setAttribute("aria-label", "File is larger than the server upload limit");
      item.append(name, size);
      list.append(item);
    });
  };

  const addReviewRow = (label, value) => {
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    term.textContent = label;
    description.textContent = value || "Not provided";
    reviewDetails.append(term, description);
  };

  const populateReview = () => {
    reviewDetails.replaceChildren();
    const identity = form.querySelector(".nk-applicant-identity");
    addReviewRow("Applicant", identity ? identity.innerText.replace(/\n+/g, " · ") : "");
    addReviewRow("Job", document.querySelector(".nk-application-company h2")?.textContent);
    addReviewRow("Organization", document.querySelector(".nk-application-company-link")?.textContent);
    addReviewRow("Cover letter", form.querySelector("#cover_letter")?.value.trim());

    form.querySelectorAll(".application-document").forEach((input) => {
      const label = input.dataset.fileLabel || input.labels?.[0]?.textContent || "Document";
      const selectedFiles = Array.from(input.files || []);
      if (selectedFiles.length === 0) {
        if (input.required) addReviewRow(label, "Required document not selected");
        return;
      }
      selectedFiles.forEach((file) => addReviewRow(label, `${file.name} (${formatSize(file.size)})`));
    });
  };

  form.querySelectorAll(".application-document").forEach((input) => {
    input.addEventListener("change", () => renderFileSelection(input));
  });

  form.addEventListener("submit", (event) => {
    if (finalSubmission) {
      reviewButton.disabled = true;
      submitButton.disabled = true;
      submitButton.textContent = "Submitting…";
      return;
    }

    event.preventDefault();
    populateReview();
    fields.hidden = true;
    review.hidden = false;
    review.focus();
    review.scrollIntoView({ behavior: "smooth", block: "center" });
  });

  editButton.addEventListener("click", () => {
    review.hidden = true;
    fields.hidden = false;
    reviewButton.focus();
  });

  submitButton.addEventListener("click", () => {
    if (!form.reportValidity()) return;
    finalSubmission = true;
    form.requestSubmit();
  });

  reviewButton.textContent = "Review before submitting";
})();
