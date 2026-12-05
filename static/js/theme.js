/* Tema: <head> içinde eşzamanlı yüklenir, gövde çizilmeden önce kayıtlı seçimi uygular. */
(function () {
  var KEY = "theme";
  var root = document.documentElement;
  var query = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function stored() {
    try {
      var value = window.localStorage.getItem(KEY);
      return value === "dark" || value === "light" ? value : null;
    } catch (error) {
      return null;
    }
  }

  function effective() {
    return root.getAttribute("data-theme") || (query && query.matches ? "dark" : "light");
  }

  var saved = stored();
  if (saved) {
    root.setAttribute("data-theme", saved);
  }

  document.addEventListener("DOMContentLoaded", function () {
    var button = document.getElementById("theme-toggle");
    if (!button) {
      return;
    }
    function sync() {
      button.setAttribute("aria-pressed", effective() === "dark" ? "true" : "false");
    }
    button.hidden = false;
    sync();
    button.addEventListener("click", function () {
      var next = effective() === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try {
        window.localStorage.setItem(KEY, next);
      } catch (error) {
        /* Depolama kapalıysa seçim yalnızca bu sayfa için geçerlidir. */
      }
      sync();
    });
    if (query && query.addEventListener) {
      query.addEventListener("change", sync);
    }
  });
})();
