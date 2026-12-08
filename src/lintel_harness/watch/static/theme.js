// Before the first paint: the theme this device chose last time; a control room is dark until told otherwise.
(function () {
  var m = document.cookie.match(/(?:^|; )room=(light|dark)/);
  document.documentElement.dataset.theme = m ? m[1] : "dark";
})();
