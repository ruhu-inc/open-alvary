// The console's theme, set before the page is first drawn so it never flashes the other one. A file of its
// own because the site's content security policy allows no inline script. The choice is made in Settings,
// under Preferences (src/console/theme.tsx); with none, the theme follows the device.
(function () {
  var device = window.matchMedia("(prefers-color-scheme: dark)");
  function apply(event) {
    var choice = event && event.detail;
    if (!choice) {
      try {
        choice = localStorage.getItem("oa_console_theme");
      } catch (e) {
        choice = null;
      }
    }
    var dark = choice === "dark" || (choice !== "light" && device.matches);
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
    var bar = document.querySelector('meta[name="theme-color"]');
    if (bar) bar.setAttribute("content", dark ? "#131311" : "#fafafa");
  }
  apply();
  device.addEventListener("change", function () {
    apply();
  });
  window.addEventListener("storage", function () {
    apply();
  });
  window.addEventListener("oa-theme", apply);
})();
