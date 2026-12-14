// Loaded only by the loopback dev server. Keep active forms intact during rebuilds.
(() => {
  let previous, pending = false;
  async function update() {
    try {
      const response = await fetch("/_dev/assets", {cache: "no-store"});
      if (!response.ok) return;
      const versions = await response.json();
      if (previous) {
        for (const [file, stamp] of Object.entries(versions)) {
          if (previous[file] === stamp) continue;
          if (file.endsWith(".css")) {
            for (const link of document.querySelectorAll('link[rel="stylesheet"]')) {
              if (new URL(link.href).pathname === "/" + file) link.href = `/${file}?v=${stamp}`;
            }
          } else pending = true;
        }
      }
      previous = versions;
      if (pending && !document.querySelector("dialog[open], :popover-open, input:focus, textarea:focus, select:focus, [contenteditable=true]:focus")) {
        location.reload();
      }
    } catch {
      // The local server may be restarting.
    } finally {
      setTimeout(update, 1000);
    }
  }
  update();
})();
