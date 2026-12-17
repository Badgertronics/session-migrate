/* Apply the saved theme before first paint to avoid a flash.
   Kept as an external file so the dashboard's CSP can stay strict
   (script-src 'self' only). */
(function () {
  "use strict";
  try {
    var saved = localStorage.getItem("sessionMigrateConsole.theme") || "system";
    var dark = saved === "dark" || (saved === "system" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document.documentElement.dataset.themePreference = saved;
  } catch (error) {
    document.documentElement.dataset.theme = "light";
  }
})();
