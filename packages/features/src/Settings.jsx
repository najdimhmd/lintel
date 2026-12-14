import { Providers } from "./Providers";
import { ProjectsSettings } from "./ProjectsSettings";
const groups = [
  [
    "General",
    "Navigation",
    [
      [
        "recent",
        "Recent builds",
        "Number of project shortcuts in the sidebar.",
      ],
      [
        "details",
        "Conversation details",
        "Show status and folder below each conversation.",
      ],
    ],
  ],
  [
    "General",
    "Accessibility",
    [["motion", "Animations", "Allow motion when your device permits it."]],
  ],
  [
    "Appearance",
    "Interface",
    [
      ["density", "Density", "Adjust spacing in the sidebar and composer."],
      [
        "contrast",
        "Contrast",
        "Strengthen or soften borders and secondary text.",
      ],
      [
        "glass",
        "Glass opacity",
        "Adjust the opacity of dialogs and the composer.",
      ],
      ["width", "Chat width", "Limit the width of messages and the composer."],
      ["preview", "Mobile preview width", "Choose the simulated device width."],
    ],
  ],
  [
    "Appearance",
    "Typography",
    [
      ["font", "Interface font", "Used throughout Lintel."],
      [
        "size",
        "Text size",
        "Scale interface labels, messages and prompt text.",
      ],
      ["mono", "Monospace font", "Used for source code and logs."],
      ["code", "Code size", "Adjust code samples and preformatted output."],
      ["wrap", "Word wrap", "Wrap long lines in code blocks and logs."],
    ],
  ],
  [
    "Chat",
    "Composer",
    [
      [
        "enter",
        "Enter to send",
        "Shift+Enter adds a line. Ctrl or ⌘ + Enter always sends.",
      ],
      [
        "history",
        "Prompt history",
        "Recall prompts with the up and down arrows.",
      ],
    ],
  ],
  [
    "Chat",
    "Messages",
    [
      [
        "markdown",
        "Render Markdown",
        "Show headings, tables, lists and code blocks.",
      ],
      ["status", "Message status", "Show delivery status next to the sender."],
    ],
  ],
];
import { useRef, useEffect, useState, Fragment } from "react";
import { Button, Dialog } from "@overbuilt/ui";
import { Icon } from "@overbuilt/icons";

const {
  values: v,
  defaults,
  fields,
  palettes,
  paletteColors,
  valid,
  save,
} = window.Lintel;
const sections = {
  General: "settings",
  Appearance: "half",
  Chat: "edit",
  Workspace: "layers",
  Projects: "folder",
  Providers: "sliders",
};
function Action({ label, icon, text, ...props }) {
  return (
    <Button title={label} aria-label={label} {...props}>
      {icon && <Icon name={icon} />}
      {(!icon || text) && label}
    </Button>
  );
}
function Preference({ item: [key, name, help], persist }) {
  const opts = fields[key],
    control = useRef(null);
  const range = typeof opts[0] === "number" && opts.length === 3;
  const props = {
    ref: control,
    "aria-label": name,
    "data-pref": key,
    onChange: (e) => {
      v[key] =
        typeof opts === "boolean"
          ? e.target.checked
          : typeof defaults[key] === "number"
            ? Number(e.target.value)
            : e.target.value;
      persist(key);
    },
  };
  return (
    <div className="setting-row">
      <div>
        <div className="row-title">
          {name}
          <Action
            label={"Reset " + name}
            icon="back"
            hidden={v[key] === defaults[key]}
            onClick={() => {
              v[key] = defaults[key];
              persist(key);
              control.current.focus();
            }}
          />
        </div>
        <small>{help}</small>
      </div>
      <div className="control">
        {typeof opts === "boolean" ? (
          <input {...props} type="checkbox" role="switch" checked={v[key]} />
        ) : range ? (
          <>
            <output>
              {v[key]}
              {key === "code" ? " px" : "%"}
            </output>
            <input
              {...props}
              type="range"
              min={opts[1]}
              max={opts[2]}
              value={v[key]}
            />
          </>
        ) : (
          <select {...props} value={v[key]}>
            {opts.map((x) => (
              <option key={x} value={x}>
                {x}
              </option>
            ))}
          </select>
        )}
      </div>
    </div>
  );
}
function download(t) {
  const a = document.createElement("a");
  a.download = "lintel-theme.json";
  a.href = URL.createObjectURL(
    new Blob([JSON.stringify(t, null, 2)], { type: "application/json" }),
  );
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
export function Settings() {
  const dialog = useRef(null),
    search = useRef(null),
    pane = useRef(null),
    file = useRef(null),
    editor = useRef(null);
  const [section, select] = useState("Appearance"),
    [query, filter] = useState(""),
    [note, notify] = useState("");
  const [editing, edit] = useState(null),
    [error, report] = useState("");
  const [, update] = useState(0);
  useEffect(() => {
    function open(event) {
      if (event?.detail === "Providers") {
        select("Providers");
        filter("");
        pane.current.scrollTop = 0;
      }
      if (document.querySelector("dialog[open]")) return;
      dialog.current.showModal();
      search.current.focus();
    }
    function key(e) {
      if (e.isComposing) return;
      if ((e.metaKey || e.ctrlKey) && e.key === ",") {
        e.preventDefault();
        open();
      }
      if (
        dialog.current.open &&
        e.key === "/" &&
        e.target !== search.current &&
        dialog.current.contains(e.target)
      ) {
        e.preventDefault();
        search.current.focus();
      }
    }
    const refresh = () => update((i) => i + 1);
    document.addEventListener("open-settings", open);
    document.addEventListener("keydown", key);
    window.addEventListener("preferences", refresh);
    return () => {
      document.removeEventListener("open-settings", open);
      document.removeEventListener("keydown", key);
      window.removeEventListener("preferences", refresh);
    };
  }, []);
  useEffect(() => {
    if (editing) editor.current.showModal();
  }, [editing]);
  function persist(key) {
    notify(
      save(key) ? "" : "Storage unavailable. Changes apply to this page only.",
    );
  }
  function reset() {
    if (!confirm("Restore device defaults? Your saved themes will be kept."))
      return;
    Object.assign(v, defaults, {
      picks: { light: "Lintel", dark: "Lintel" },
      mode: "dark",
    });
    persist("reset");
  }
  const themes = [
    ...Object.entries(palettes).map(([name, [light, dark]]) => ({
      name,
      light,
      dark,
    })),
    ...v.custom,
  ];
  function install(t, old) {
    if (!valid(t) || themes.some((x) => x.name === t.name && x !== old))
      throw Error("Choose a unique name and two six-digit hex colors.");
    if (old) {
      v.custom.splice(v.custom.indexOf(old), 1, t);
      for (const mode of ["light", "dark"])
        if (v.picks[mode] === old.name) v.picks[mode] = t.name;
    } else {
      v.custom.push(t);
      v.picks[document.documentElement.dataset.theme] = t.name;
    }
    persist("palette");
  }
  async function upload(e) {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    try {
      if (f.size > 16384) throw Error();
      const { name, light, dark } = JSON.parse(await f.text());
      install({ name, light, dark });
    } catch {
      notify(
        "Use a Lintel theme JSON file with a unique name and light and dark hex colors.",
      );
    }
  }
  const term = query.trim().toLowerCase();
  const matches = (tab, text) =>
    term ? (tab + " " + text).toLowerCase().includes(term) : section === tab;
  const connections = matches(
    "Providers",
    "models Claude OpenAI Anthropic OpenRouter local",
  );
  const schemes = matches("Appearance", "Color scheme System Light Dark");
  const gallery = matches(
    "Appearance",
    "Themes " + themes.map((t) => t.name).join(" "),
  );
  const visible = groups
    .map(([tab, heading, items]) => [
      heading,
      items.filter(
        (item) =>
          matches(tab, heading + " " + item.join(" ")) ||
          (!term &&
            section === "Workspace" &&
            ["recent", "details", "preview", "width"].includes(item[0])),
      ),
    ])
    .filter(([, items]) => items.length);
  return (
    <>
      <Dialog
        id="settings"
        ref={dialog}
        aria-label="Settings"
        onClose={() => {
          filter("");
          select("Appearance");
          pane.current.scrollTop = 0;
          document.getElementById("open-settings").focus();
        }}
      >
        <div className="settings-side">
          <div className="settings-search">
            <Icon name="find" />
            <input
              type="search"
              ref={search}
              placeholder="Search"
              aria-label="Search settings"
              value={query}
              onChange={() => {}}
              onInput={(e) => {
                filter(e.target.value);
                pane.current.scrollTop = 0;
              }}
            />
            <kbd>/</kbd>
          </div>
          <div className="links">
            {Object.entries(sections).map(([name, icon]) => (
              <Action
                key={name}
                label={name}
                icon={icon}
                text
                aria-current={!term && section === name ? "page" : undefined}
                onClick={() => {
                  select(name);
                  filter("");
                  pane.current.scrollTop = 0;
                }}
              />
            ))}
          </div>
          <div className="signature">
            <Icon name="lintel" />
            Lintel
          </div>
        </div>
        <div className="settings-main">
          <div className="settings-bar">
            <span>Settings</span>
            <span>/</span>
            <strong>{term ? "Search" : section}</strong>
            <Action
              label="Restore device defaults"
              icon="back"
              text
              onClick={reset}
            />
            <Button
              id="settings-close"
              data-close=""
              aria-label="Close settings"
            >
              <Icon name="no" />
            </Button>
          </div>
          <div role="status">{note}</div>
          <div ref={pane} className="settings-scroll">
            <div className="settings-content">
              {connections && <Providers />}
              {!term && section === "Projects" && <ProjectsSettings />}
              {schemes && (
                <>
                  <h2>Color scheme</h2>
                  <div className="tiles">
                    {["system", "light", "dark"].map((mode) => (
                      <Button
                        key={mode}
                        data-theme-choice={mode}
                        aria-pressed={v.mode === mode}
                        onClick={() => {
                          v.mode = mode;
                          persist("mode");
                        }}
                      >
                        <div className={"mock " + mode}>
                          {["day", "night"].map((c) => (
                            <div key={c} className={c}>
                              <i />
                              <b />
                              <em />
                              <u />
                            </div>
                          ))}
                        </div>
                        {mode[0].toUpperCase() + mode.slice(1)}
                      </Button>
                    ))}
                  </div>
                </>
              )}
              {gallery && (
                <>
                  <h2>
                    Themes
                    <Action
                      label="Create theme"
                      icon="edit"
                      text
                      onClick={() =>
                        edit({
                          theme: themes.find(
                            (t) =>
                              t.name ===
                              v.picks[document.documentElement.dataset.theme],
                          ),
                        })
                      }
                    />
                    <Action
                      label="Add theme"
                      onClick={() => file.current.click()}
                    />
                  </h2>
                  <div className="tiles gallery">
                    {themes.map((t) => (
                      <div key={t.name} className="tile">
                        <div className="swatches">
                          {["light", "dark"].map((mode) => (
                            <Button
                              key={mode}
                              className={"pick " + mode}
                              aria-label={t.name + " " + mode}
                              title={"Use " + t.name + " in " + mode + " mode"}
                              aria-pressed={v.picks[mode] === t.name}
                              style={Object.fromEntries(
                                Object.entries(paletteColors(t.name, mode)).map(
                                  ([k, val]) => ["--sample-" + k, val],
                                ),
                              )}
                              onClick={() => {
                                v.picks[mode] = t.name;
                                persist("palette");
                              }}
                            >
                              <Icon name={mode === "light" ? "sun" : "moon"} />
                              <Icon name="ok" />
                            </Button>
                          ))}
                        </div>
                        <span className="tile-name">{t.name}</span>
                        <div className="actions">
                          <Action
                            label={"Duplicate " + t.name}
                            icon="duplicate"
                            onClick={() => edit({ theme: t })}
                          />
                          {v.custom.includes(t) && (
                            <>
                              <Action
                                label={"Edit " + t.name}
                                icon="edit"
                                onClick={() =>
                                  edit({ theme: t, existing: true })
                                }
                              />
                              <Action
                                label={"Export " + t.name}
                                icon="file"
                                onClick={() => download(t)}
                              />
                              <Action
                                label={"Delete " + t.name}
                                icon="no"
                                onClick={() => {
                                  if (!confirm("Delete " + t.name + "?"))
                                    return;
                                  v.custom = v.custom.filter((x) => x !== t);
                                  for (const mode of ["light", "dark"])
                                    if (v.picks[mode] === t.name)
                                      v.picks[mode] = "Lintel";
                                  persist("palette");
                                }}
                              />
                            </>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </>
              )}
              {visible.map(([heading, items]) => (
                <Fragment key={heading}>
                  <h2>{heading}</h2>
                  <div className="group">
                    {items.map((item) => (
                      <Preference key={item[0]} item={item} persist={persist} />
                    ))}
                    {heading === "Typography" && (
                      <div className="sample">
                        Review the changes in <strong>workspace.js</strong>
                        <pre>
                          <div>− const mode = 'dark';</div>
                          <div>+ const mode = 'system';</div>❯ pytest -q ✓
                          passed
                        </pre>
                      </div>
                    )}
                  </div>
                </Fragment>
              ))}
              {!connections && !schemes && !gallery && !visible.length && (term || section !== "Projects") && (
                <p>No matching settings.</p>
              )}
            </div>
          </div>
        </div>
        <input hidden ref={file} type="file" accept=".json" onChange={upload} />
      </Dialog>
      {editing && (
        <Dialog
          id="theme-editor"
          ref={editor}
          onClose={() => {
            edit(null);
            report("");
          }}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const data = new FormData(e.currentTarget);
              try {
                install(
                  {
                    name: data.get("name").trim(),
                    light: data.get("light"),
                    dark: data.get("dark"),
                  },
                  editing.existing ? editing.theme : null,
                );
                editor.current.close();
              } catch (err) {
                report(err.message);
              }
            }}
          >
            <strong>{editing.existing ? "Edit theme" : "Create theme"}</strong>
            <input
              name="name"
              required
              maxLength={36}
              defaultValue={editing.existing ? editing.theme.name : ""}
              placeholder="Theme name"
              aria-label="Theme name"
            />
            <label>
              Light accent
              <input
                name="light"
                type="color"
                defaultValue={editing.theme.light}
              />
            </label>
            <label>
              Dark accent
              <input
                name="dark"
                type="color"
                defaultValue={editing.theme.dark}
              />
            </label>
            <small role="alert">{error}</small>
            <div className="control">
              <Button data-close="">Cancel</Button>
              <Button type="submit">Save theme</Button>
            </div>
          </form>
        </Dialog>
      )}
    </>
  );
}
