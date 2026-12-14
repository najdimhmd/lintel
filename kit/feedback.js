// Optional development-only bridge: return a structural selector, never page text.
(() => {
  const owner = document.currentScript.dataset.lintelOrigin;
  if (!owner) return;
  window.addEventListener("message", event => {
    if (event.source !== parent || event.origin !== owner ||
        event.data?.type !== "lintel:point" || !event.ports[0]) return;
    const {x, y} = event.data;
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    let node = document.elementFromPoint(x, y);
    const path = [];
    while (node && path.length < 7) {
      let index = 1;
      for (let s = node.previousElementSibling; s; s = s.previousElementSibling) {
        if (s.localName === node.localName) index++;
      }
      path.unshift(`${node.localName}:nth-of-type(${index})`);
      node = node.parentElement;
    }
    event.ports[0].postMessage(path.join(" > "));
  });
})();
