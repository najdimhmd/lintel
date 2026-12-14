(() => {
  const { h, icon, $ } = window.HW;
  const { values: v, defaults, fields, palettes, paletteColors, valid, save } = window.Lintel;
  const sections = { General: "settings", Appearance: "half", Chat: "edit", Workspace: "layers" };
  const groups = [
    [
      "General",
      "Navigation",
      [
        ["recent", "Recent builds", "Number of project shortcuts in the sidebar."],
        ["details", "Conversation details", "Show status and folder below each conversation."],
      ],
    ],
    ["General", "Accessibility", [["motion", "Animations", "Allow motion when your device permits it."]]],
    [
      "Appearance",
      "Interface",
      [
        ["density", "Density", "Adjust spacing in the sidebar and composer."],
        ["contrast", "Contrast", "Strengthen or soften borders and secondary text."],
        ["glass", "Glass opacity", "Adjust the opacity of dialogs and the composer."],
        ["width", "Chat width", "Limit the width of messages and the composer."],
        ["preview", "Mobile preview width", "Choose the simulated device width."],
      ],
    ],
    [
      "Appearance",
      "Typography",
      [
        ["font", "Interface font", "Used throughout Lintel."],
        ["size", "Text size", "Scale interface labels, messages and prompt text."],
        ["mono", "Monospace font", "Used for source code and logs."],
        ["code", "Code size", "Adjust code samples and preformatted output."],
        ["wrap", "Word wrap", "Wrap long lines in code blocks and logs."],
      ],
    ],
    [
      "Chat",
      "Composer",
      [
        ["enter", "Enter to send", "Shift+Enter adds a line. Ctrl or ⌘ + Enter always sends."],
        ["history", "Prompt history", "Recall prompts with the up and down arrows."],
      ],
    ],
    [
      "Chat",
      "Messages",
      [
        ["markdown", "Render Markdown", "Show headings, tables, lists and code blocks."],
        ["status", "Message status", "Show delivery status next to the sender."],
      ],
    ],
  ];
  const search = h("input", { type: "search", placeholder: "Search", "aria-label": "Search settings" });
  const nav = h("div.links"),
    title = h("strong"),
    content = h("div.settings-content"),
    note = h("div", { role: "status" });
  const pane = h("div.settings-scroll", content);
  let section = "Appearance";
  function action(label, fn, symbol, text = false) {
    return h(
      "button",
      { type: "button", title: label, "aria-label": label, on: { click: fn } },
      symbol ? icon(symbol) : null,
      !symbol || text ? label : null
    );
  }
  function persist(k) {
    note.textContent = save(k) ? "" : "Storage unavailable. Changes apply to this page only.";
  }
  function reset() {
    if (!confirm("Restore device defaults? Your saved themes will be kept.")) return;
    Object.assign(v, defaults, { picks: { light: "Lintel", dark: "Lintel" }, mode: "dark" });
    persist("reset");
  }
  const dialog = h(
    "dialog",
    { id: "settings", "aria-label": "Settings" },
    h(
      "div.settings-side",
      h("div.settings-search", icon("find"), search, h("kbd", "/")),
      nav,
      h("div.signature", icon("lintel"), "Lintel")
    ),
    h(
      "div.settings-main",
      h(
        "div.settings-bar",
        h("span", "Settings"),
        h("span", "/"),
        title,
        action("Restore device defaults", reset, "back", true),
        h(
          "button",
          { id: "settings-close", "aria-label": "Close settings", on: { click: () => dialog.close() } },
          icon("no")
        )
      ),
      note,
      pane
    )
  );
  document.body.append(dialog);
  function row([key, name, help]) {
    const opts = fields[key],
      label = { "aria-label": name, "data-pref": key };
    const toggle = typeof opts === "boolean",
      range = typeof opts[0] === "number" && opts.length === 3;
    const control = toggle
      ? h("input", { ...label, type: "checkbox", role: "switch", checked: v[key] })
      : range
      ? h("input", { ...label, type: "range", min: opts[1], max: opts[2], value: v[key] })
      : h(
          "select",
          label,
          opts.map((x) => h("option", { value: x, selected: x === v[key] }, x))
        );
    const value = h("output");
    const undo = action(
      "Reset " + name,
      () => {
        v[key] = defaults[key];
        persist(key);
        draw();
        dialog.querySelector('[data-pref="' + key + '"]')?.focus();
      },
      "back"
    );
    function refresh() {
      undo.hidden = v[key] === defaults[key];
      value.textContent = v[key] + (key === "code" ? " px" : "%");
    }
    refresh();
    control.oninput = () => {
      v[key] = toggle
        ? control.checked
        : typeof defaults[key] === "number"
        ? Number(control.value)
        : control.value;
      persist(key);
      refresh();
    };
    return h(
      "div.setting-row",
      h("div", h("div.row-title", name, undo), h("small", help)),
      h("div.control", range ? value : null, control)
    );
  }
  function schemes() {
    return h(
      "div.tiles",
      ["system", "light", "dark"].map((mode) => {
        const label = mode[0].toUpperCase() + mode.slice(1);
        const b = h(
          "button",
          { "data-theme-choice": mode, "aria-pressed": String(v.mode === mode) },
          h(
            "div.mock." + mode,
            ["day", "night"].map((c) => h("div." + c, h("i"), h("b"), h("em"), h("u")))
          ),
          label
        );
        b.onclick = () => {
          v.mode = mode;
          persist("mode");
          for (const x of b.parentNode.children) x.setAttribute("aria-pressed", String(x === b));
        };
        return b;
      })
    );
  }
  const themes = () => [
    ...Object.entries(palettes).map(([name, [light, dark]]) => ({ name, light, dark })),
    ...v.custom,
  ];
  function install(t, old) {
    if (!valid(t) || themes().some((x) => x.name === t.name && x !== old))
      throw Error("Choose a unique name and two six-digit hex colors.");
    if (old) v.custom.splice(v.custom.indexOf(old), 1, t);
    else v.custom.push(t);
    if (old) {
      for (const mode of ["light", "dark"]) if (v.picks[mode] === old.name) v.picks[mode] = t.name;
    } else v.picks[document.documentElement.dataset.theme] = t.name;
    persist("palette");
    draw();
  }
  function edit(t, existing = false) {
    const name = h("input", {
      required: true,
      maxlength: 36,
      value: existing ? t.name : "",
      placeholder: "Theme name",
      "aria-label": "Theme name",
    });
    const light = h("input", { type: "color", value: t.light }),
      dark = h("input", { type: "color", value: t.dark });
    const error = h("small", { role: "alert" });
    const form = h(
      "form",
      h("strong", existing ? "Edit theme" : "Create theme"),
      name,
      h("label", "Light accent", light),
      h("label", "Dark accent", dark),
      error,
      h(
        "div.control",
        action("Cancel", () => editor.close()),
        h("button", { type: "submit" }, "Save theme")
      )
    );
    const editor = h("dialog", { id: "theme-editor" }, form);
    document.body.append(editor);
    editor.onclose = () => editor.remove();
    form.onsubmit = (e) => {
      e.preventDefault();
      try {
        install({ name: name.value.trim(), light: light.value, dark: dark.value }, existing ? t : null);
        editor.close();
      } catch (err) {
        error.textContent = err.message;
      }
    };
    editor.showModal();
    name.focus();
  }
  function download(t) {
    const a = h("a", { download: "lintel-theme.json" });
    a.href = URL.createObjectURL(new Blob([JSON.stringify(t, null, 2)], { type: "application/json" }));
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  const file = h("input", { type: "file", accept: ".json" });
  file.onchange = async () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    try {
      if (f.size > 16384) throw Error();
      const { name, light, dark } = JSON.parse(await f.text());
      install({ name, light, dark });
    } catch {
      note.textContent = "Use a Lintel theme JSON file with a unique name and light and dark hex colors.";
    }
  };
  function gallery() {
    return h(
      "div.tiles.gallery",
      themes().map((t) => {
        const pick = h(
          "div.swatches",
          ["light", "dark"].map((mode) => {
            const label = t.name + " " + mode;
            const swatch = h(
              "button.pick." + mode,
              {
                "aria-label": label,
                title: "Use " + t.name + " in " + mode + " mode",
                "aria-pressed": String(v.picks[mode] === t.name),
              },
              icon(mode === "light" ? "sun" : "moon"),
              icon("ok")
            );
            for (const [key, value] of Object.entries(paletteColors(t.name, mode)))
              swatch.style.setProperty("--sample-" + key, value);
            swatch.onclick = () => {
              v.picks[mode] = t.name;
              persist("palette");
              for (const b of dialog.querySelectorAll(".pick." + mode))
                b.setAttribute("aria-pressed", String(b === swatch));
            };
            return swatch;
          })
        );
        return h(
          "div.tile",
          pick,
          h("span.tile-name", t.name),
          h(
            "div.actions",
            action("Duplicate " + t.name, () => edit(t), "duplicate"),
            v.custom.includes(t)
              ? [
                  action("Edit " + t.name, () => edit(t, true), "edit"),
                  action("Export " + t.name, () => download(t), "file"),
                  action(
                    "Delete " + t.name,
                    () => {
                      if (!confirm("Delete " + t.name + "?")) return;
                      v.custom = v.custom.filter((x) => x !== t);
                      for (const mode of ["light", "dark"])
                        if (v.picks[mode] === t.name) v.picks[mode] = "Lintel";
                      persist("palette");
                      draw();
                    },
                    "no"
                  ),
                ]
              : null
          )
        );
      })
    );
  }
  function draw() {
    const term = search.value.trim().toLowerCase();
    title.textContent = term ? "Search" : section;
    nav.replaceChildren(
      ...Object.entries(sections).map(([name, symbol]) => {
        const b = action(
          name,
          () => {
            section = name;
            search.value = "";
            draw();
            pane.scrollTop = 0;
            nav.querySelector("[aria-current]")?.focus();
          },
          symbol,
          true
        );
        if (name === section && !term) b.setAttribute("aria-current", "page");
        return b;
      })
    );
    content.replaceChildren();
    function matches(tab, text) {
      return term ? (tab + " " + text).toLowerCase().includes(term) : section === tab;
    }
    if (matches("Appearance", "Color scheme System Light Dark"))
      content.append(h("h2", "Color scheme"), schemes());
    if (
      matches(
        "Appearance",
        "Themes " +
          themes()
            .map((t) => t.name)
            .join(" ")
      )
    )
      content.append(
        h(
          "h2",
          "Themes",
          action(
            "Create theme",
            () => edit(themes().find((t) => t.name === v.picks[document.documentElement.dataset.theme])),
            "edit",
            true
          ),
          action("Add theme", () => file.click())
        ),
        gallery()
      );
    for (const [tab, heading, items] of groups) {
      const rows = items.filter(
        (item) =>
          matches(tab, heading + " " + item.join(" ")) ||
          (section === "Workspace" && !term && ["recent", "details", "preview", "width"].includes(item[0]))
      );
      if (!rows.length) continue;
      const card = h("div.group", rows.map(row));
      if (heading === "Typography")
        card.append(
          h(
            "div.sample",
            "Review the changes in ",
            h("strong", "workspace.js"),
            h(
              "pre",
              h("div", "− const mode = 'dark';"),
              h("div", "+ const mode = 'system';"),
              "❯ pytest -q   ✓ passed"
            )
          )
        );
      content.append(h("h2", heading), card);
    }
    if (!content.children.length) content.append(h("p", "No matching settings."));
  }
  search.oninput = () => {
    draw();
    pane.scrollTop = 0;
  };
  function open() {
    if (document.querySelector("dialog[open]")) return;
    draw();
    dialog.showModal();
    search.focus();
  }
  $("open-settings").onclick = open;
  dialog.onclose = () => {
    search.value = "";
    section = "Appearance";
    pane.scrollTop = 0;
    $("open-settings").focus();
  };
  dialog.onclick = (e) => {
    if (e.target === dialog) dialog.close();
  };
  document.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if ((e.metaKey || e.ctrlKey) && e.key === ",") {
      e.preventDefault();
      open();
    }
    if (dialog.open && e.key === "/" && e.target !== search && dialog.contains(e.target)) {
      e.preventDefault();
      search.focus();
    }
  });
  window.addEventListener("preferences", (e) => {
    if (e.detail === "reset" && dialog.open) draw();
  });
})();
