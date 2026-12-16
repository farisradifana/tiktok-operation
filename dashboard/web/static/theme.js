// Applies the saved light/dark choice before the first paint, so the page never flashes the other theme.
(function () {
  try {
    var t = localStorage.getItem("tt-theme");
    if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
  } catch (e) { /* storage blocked: follow the system */ }
})();
