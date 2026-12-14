// Resolve the choice before the first paint, including a system theme changed while away.
(function () {
  var m = document.cookie.match(/(?:^|; )room=(light|dark|system)(?:;|$)/);
  var mode = m ? m[1] : "dark";
  document.documentElement.dataset.preference = mode;
  document.documentElement.dataset.theme = mode === "system"
    ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : mode;
})();
