(() => {
  const form = document.querySelector("[data-job-form]");
  if (!form) return;

  const field = (selector) => form.querySelector(selector);
  const output = (selector) => document.querySelector(selector);
  const title = field("[data-preview-title]");
  const description = field("[data-preview-description]");
  const employment = field("[data-preview-employment]");
  const arrangement = field("[data-preview-arrangement]");
  const location = field("[data-preview-location]");
  const region = field("[data-region-select]");
  const district = field("[data-district-select]");
  const salaryMin = field("[data-preview-salary-min]");
  const salaryMax = field("[data-preview-salary-max]");
  const salaryVisible = field("[data-preview-salary-visible]");
  const submitButton = field("[data-job-submit]");
  const fallbackText = (value, fallback) => value.trim() || fallback;
  const labelValue = (select, fallback) => {
    const option = select.options[select.selectedIndex];
    return option && option.value ? option.textContent.trim() : fallback;
  };

  const updatePreview = () => {
    output("[data-preview-title-output]").textContent = fallbackText(title.value, "Your job title");
    output("[data-preview-description-output]").textContent = fallbackText(
      description.value,
      "A short job overview will appear here as you write.",
    );
    output("[data-preview-employment-output]").textContent = labelValue(employment, "Employment type");
    output("[data-preview-arrangement-output]").textContent = labelValue(arrangement, "Work arrangement");
    const locationParts = [
      location.value.trim(),
      labelValue(district, ""),
      labelValue(region, ""),
    ].filter(Boolean);
    output("[data-preview-location-output]").textContent = locationParts.length
      ? locationParts.join(", ")
      : "Location";

    const salaryOutput = output("[data-preview-salary-output]");
    const minimum = salaryMin.value.trim();
    const maximum = salaryMax.value.trim();
    if (salaryVisible.checked && (minimum || maximum)) {
      const range = minimum && maximum
        ? `GH₵ ${minimum} – ${maximum}`
        : minimum
          ? `From GH₵ ${minimum}`
          : `Up to GH₵ ${maximum}`;
      salaryOutput.textContent = range;
      salaryOutput.hidden = false;
    } else {
      salaryOutput.textContent = "";
      salaryOutput.hidden = true;
    }
  };

  const updateDistrictOptions = () => {
    const selectedRegion = region.value;
    Array.from(district.querySelectorAll("optgroup[data-region-code]")).forEach((group) => {
      group.disabled = Boolean(selectedRegion) && group.dataset.regionCode !== selectedRegion;
    });

    const selectedOption = district.options[district.selectedIndex];
    if (
      selectedOption &&
      selectedOption.dataset.regionCode &&
      selectedRegion &&
      selectedOption.dataset.regionCode !== selectedRegion
    ) {
      district.value = "";
    }
  };

  [title, description, employment, arrangement, location, salaryMin, salaryMax, salaryVisible]
    .forEach((element) => element.addEventListener("input", updatePreview));
  [employment, arrangement, salaryVisible].forEach((element) => {
    element.addEventListener("change", updatePreview);
  });
  region.addEventListener("change", () => {
    updateDistrictOptions();
    updatePreview();
  });
  district.addEventListener("change", updatePreview);

  form.addEventListener("submit", (event) => {
    if (form.dataset.submitting === "true") {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = "true";
    submitButton.disabled = true;
    submitButton.textContent = submitButton.textContent === "Save changes"
      ? "Saving changes…"
      : "Saving draft…";
  });

  updateDistrictOptions();
  updatePreview();
})();
