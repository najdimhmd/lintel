// Resolve saved device preferences before first paint on every surface.
(() => {
  const root = document.documentElement,
    media = matchMedia("(prefers-color-scheme: dark)");
  const key = "lintel.settings.v1";
  const palettes = {
    Lintel: ["#0969df", "#69b4ff"],
    Terracotta: ["#a63d30", "#ff9581"],
    Patina: ["#006c68", "#50dec6"],
    Blueprint: ["#2645af", "#86aaff"],
    Ochre: ["#875800", "#ffcd63"],
    Amethyst: ["#7934a3", "#da9aff"],
    Graphite: ["#292929", "#efefef"],
  };
  const graphite = {
    dark: {
      bg: "oklch(0.19168 0.001992 286.21)",
      bg2: "oklch(0.19168 0.001992 286.21)",
      panel: "oklch(0.247759 0 0)",
      panel2: "oklch(0.260325 0 0)",
      ink: "oklch(0.970151 0 0)",
      mut: "oklch(0.650041 0 0)",
      dim: "oklch(0.731595 0 0)",
      line: "oklch(0.269009 0.001828 286.276)",
      line2: "oklch(0.321465 0.001748 286.301)",
      acc: "oklch(0.970151 0 0)",
      on: "oklch(0.19168 0.001992 286.21)",
      bad: "oklch(0.710712 0.181847 24.751)",
      warn: "oklch(0.7631 0.149218 44.196)",
      live: "oklch(0.692697 0.162182 258.764)",
      tint: "oklch(0.692697 0.162182 258.764)",
      "code-bg": "oklch(0.2182 0.001928 286.239)",
      "code-ink": "oklch(0.91887 0 0)",
    },
    light: {
      bg: "oklch(0.991069 0 0)",
      bg2: "oklch(0.991069 0 0)",
      panel: "oklch(1 0 0)",
      panel2: "oklch(0.991069 0 0)",
      ink: "oklch(0.191251 0 0)",
      mut: "oklch(0.538237 0 0)",
      dim: "oklch(0.538237 0 0)",
      line: "oklch(0.92494 0 0)",
      line2: "oklch(0.848322 0 0)",
      acc: "oklch(0.191251 0 0)",
      on: "oklch(0.991069 0 0)",
      bad: "oklch(0.517925 0.195708 14.313)",
      warn: "oklch(0.576112 0.182546 39.534)",
      live: "oklch(0.561171 0.136555 249.943)",
      tint: "oklch(0.561171 0.136555 249.943)",
      "code-bg": "oklch(0.964154 0 0)",
      "code-ink": "oklch(0.191251 0 0)",
    },
  };
  const fields = {
    density: ["Compact", "Comfortable"],
    recent: [6, 3, 10, 20],
    details: true,
    motion: true,
    contrast: [100, 80, 150],
    glass: [92, 55, 100],
    width: ["Full", "680px", "840px", "1040px"],
    preview: ["390px", "320px", "430px", "768px"],
    font: ["System", "Arial", "Georgia", "Verdana"],
    size: [100, 85, 125],
    mono: ["System", "Menlo", "Consolas", "Courier New"],
    code: [13, 11, 20],
    wrap: true,
    enter: true,
    history: true,
    markdown: true,
    status: true,
  };
  const defaults = Object.fromEntries(
    Object.entries(fields).map(([k, v]) => [k, Array.isArray(v) ? v[0] : v])
  );
  const values = {};
  function valid(t) {
    return (
      t &&
      typeof t.name === "string" &&
      t.name.trim() &&
      t.name.length <= 36 &&
      [t.light, t.dark].every((c) => typeof c === "string" && /^#[0-9a-f]{6}$/i.test(c))
    );
  }
  function load() {
    let data = {};
    try {
      data = JSON.parse(localStorage.getItem(key)) || {};
    } catch {}
    Object.assign(values, defaults);
    for (const [k, v] of Object.entries(fields)) {
      const x = data[k];
      if (
        Array.isArray(v)
          ? v.length === 3 && typeof v[0] === "number"
            ? Number.isInteger(x) && x >= v[1] && x <= v[2]
            : v.includes(x)
          : typeof x === "boolean"
      )
        values[k] = x;
    }
    if (!data.picks) values.density = defaults.density;
    values.custom = [];
    for (const t of Array.isArray(data.custom) ? data.custom : []) {
      if (valid(t) && !Object.hasOwn(palettes, t.name) && !values.custom.some((c) => c.name === t.name))
        values.custom.push({ name: t.name, light: t.light, dark: t.dark });
    }
    // Migrate the original shared selection to both schemes on first load.
    values.picks = {};
    for (const mode of ["light", "dark"]) {
      const name = data.picks?.[mode] ?? data.palette;
      values.picks[mode] =
        typeof name === "string" &&
        (Object.hasOwn(palettes, name) || values.custom.some((c) => c.name === name))
          ? name
          : "Lintel";
    }
    values.mode = document.cookie.match(/(?:^|; *)room=(light|dark|system)(?:;|$)/)?.[1] || "dark";
  }
  function paletteColors(name, mode) {
    const light = mode === "light";
    if (name === "Graphite") return graphite[mode];
    const accent = Object.hasOwn(palettes, name)
      ? palettes[name][light ? 0 : 1]
      : values.custom.find((t) => t.name === name)[mode];
    if (name === "Lintel")
      return {
        acc: accent,
        bg: light ? "#f2f2f7" : "#0b0c10",
        panel: light ? "#fff" : "#1c1c1e",
        ink: light ? "#1c1c1e" : "#f5f5f7",
      };
    const colors = { acc: accent, live: accent, ink: light ? "#19191d" : "#fafafa" };
    colors.tint = "color-mix(in srgb," + accent + " " + (light ? 90 : 50) + "%,black)";
    for (const [i, k] of ["bg", "bg2", "panel", "panel2", "line", "line2"].entries()) {
      colors[k] =
        "color-mix(in srgb," +
        accent +
        " " +
        (light ? [8, 4, 1, 12, 22, 38] : [6, 10, 14, 20, 28, 42])[i] +
        "%," +
        (light ? "white" : "#090910") +
        ")";
    }
    return colors;
  }
  function apply(change) {
    const v = values,
      mode = v.mode === "system" ? (media.matches ? "dark" : "light") : v.mode;
    root.dataset.preference = v.mode;
    root.dataset.theme = mode;
    root.dataset.density = v.density;
    for (const k of ["details", "motion", "wrap", "status"]) root.dataset[k] = v[k];
    const name = v.picks[mode];
    const colors = name === "Lintel" ? {} : paletteColors(name, mode);
    for (const k of Object.keys(graphite.dark)) root.style.setProperty("--" + k, colors[k] || "");
    const vars = {
      sans: v.font === "System" ? "" : v.font + ", sans-serif",
      mono: v.mono === "System" ? "" : v.mono + ", monospace",
      "code-size": v.code + "px",
      "chat-width": v.width === "Full" ? "100%" : v.width,
      "preview-size": v.preview,
      "glass-alpha": v.glass + "%",
      "ui-scale": v.size / 100,
    };
    for (const [k, x] of Object.entries(vars)) root.style.setProperty("--" + k, x);
    if (v.contrast !== 100)
      for (const k of ["line", "line2", "mut", "dim"]) {
        const color = getComputedStyle(root).getPropertyValue("--" + k);
        root.style.setProperty(
          "--" + k,
          "color-mix(in srgb," +
            color +
            ",var(" +
            (v.contrast > 100 ? "--ink" : "--bg") +
            ") " +
            Math.abs(v.contrast - 100) +
            "%)"
        );
      }
    if (change) window.dispatchEvent(new CustomEvent("preferences", { detail: change }));
  }
  function save(change) {
    document.cookie = "room=" + values.mode + "; path=/; max-age=31536000; samesite=lax";
    apply(change);
    try {
      localStorage.setItem(key, JSON.stringify(values));
      return true;
    } catch {
      return false;
    }
  }
  load();
  apply();
  media.addEventListener("change", () => apply("system"));
  window.addEventListener("storage", (e) => {
    if (e.key === key || e.key === null) {
      load();
      apply("reset");
    }
  });
  window.Lintel = { values, defaults, fields, palettes, paletteColors, valid, save };
})();
