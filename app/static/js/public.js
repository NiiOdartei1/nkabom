/* Minimal progressive enhancement for public Nkabom navigation. */
(function () {
  "use strict";

  var navbar = document.querySelector(".nk-navbar");
  if (navbar) {
    var updateNavbarElevation = function () {
      navbar.classList.toggle("is-scrolled", window.scrollY > 8);
    };
    updateNavbarElevation();
    window.addEventListener("scroll", updateNavbarElevation, { passive: true });
  }

  var navCollapse = document.getElementById("nkabomNavbar");
  if (navCollapse && window.bootstrap && window.bootstrap.Collapse) {
    navCollapse.querySelectorAll('a[href*="#"]').forEach(function (link) {
      link.addEventListener("click", function () {
        if (navCollapse.classList.contains("show")) {
          var instance = window.bootstrap.Collapse.getOrCreateInstance(navCollapse);
          instance.hide();
        }
      });
    });
  }
})();
