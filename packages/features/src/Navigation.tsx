import { useState, useRef, useEffect } from "react";
import { Icon } from "@overbuilt/icons";
import { Button, Dialog } from "@overbuilt/ui";
import { useProjects } from "@overbuilt/react";
import { projectName, STATUS } from "./ui.js";
import { watchAlerts } from "./notifications";

export function Navigation({ workspace }: { workspace: boolean }) {
  useEffect(watchAlerts, []);
  const path = location.pathname,
    params = new URLSearchParams(location.search);
  const project = path.startsWith("/p/")
    ? decodeURIComponent(path.slice(3))
    : params.get("project");
  const session = params.get("session"),
    suffix = session ? "?session=" + encodeURIComponent(session) : "";
  const links = [
    ["Workspace", "/workspace" + suffix, "panels", path === "/workspace"],
    ["Builds", "/", "layers", !workspace],
    [
      "Logs",
      "/logs" + (project ? "?project=" + encodeURIComponent(project) : suffix),
      "pulse",
      path === "/logs",
    ],
  ] as const;
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const projects = useProjects(open);
  const matches = projects?.filter((p) =>
    [projectName(p), p.workspace, p.id, (p as { branch?: string }).branch]
      .join(" ")
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  );
  function search() {
    if (workspace) document.getElementById("jump")?.click();
    else {
      setOpen(true);
      dialog.current?.showModal();
      dialog.current?.querySelector("input")?.focus();
    }
  }
  useEffect(() => {
    if (workspace) return;
    function shortcut(e: KeyboardEvent) {
      if (
        (e.ctrlKey || e.metaKey) &&
        e.key.toLowerCase() === "k" &&
        !e.isComposing &&
        !document.querySelector("dialog[open]")
      ) {
        e.preventDefault();
        search();
      }
    }
    document.addEventListener("keydown", shortcut);
    return () => document.removeEventListener("keydown", shortcut);
  }, [workspace]);
  const label = "Commands";
  const actions = [
    ["Deliver from a brief", "ship"],
    ["New conversation", "new"],
    ["Plan and launch a build", "plan"],
    ["Start parallel builds", "parallel"],
    ["Switch model", "model"],
    ["Run options", "options"],
    ["Build notifications", "notifications"],
  ].filter(([name]) => name.toLowerCase().includes(query.trim().toLowerCase()));
  return (
    <>
      <header className="app-header" id="app-header">
        <a className="app-logo" href="/workspace" aria-label="Lintel workspace">
          <Icon name="lintel" />
          <span>Lintel</span>
        </a>
        <nav className="app-nav" aria-label="Main navigation">
          {links.map(([title, url, icon, current]) => (
            <a
              key={title}
              href={url}
              data-nav={title.toLowerCase()}
              aria-current={current ? "page" : undefined}
            >
              <Icon name={icon} />
              {title}
            </a>
          ))}
        </nav>
        <Button
          className="nav-search"
          aria-label={label}
          aria-haspopup="dialog"
          aria-keyshortcuts="Control+k Meta+k"
          onClick={search}
        >
          <Icon name="find" />
          <span>{label}</span>
          <kbd>{/Mac/.test(navigator.platform) ? "⌘ K" : "Ctrl K"}</kbd>
        </Button>
        <Button
          id="open-settings"
          title="Settings"
          aria-label="Settings"
          aria-haspopup="dialog"
          onClick={() => document.dispatchEvent(new Event("open-settings"))}
        >
          <Icon name="settings" />
        </Button>
      </header>
      {!workspace && (
        <Dialog
          ref={dialog}
          className="sheet command-sheet"
          aria-label="Find a build"
          onClose={() => {
            setOpen(false);
            setQuery("");
          }}
        >
          <div className="box">
            <header>
              <h2>Commands and builds</h2>
              <Button data-close="" aria-label="Close">
                <Icon name="no" />
              </Button>
            </header>
            <div
              className="body"
              onKeyDown={(e) => {
                const rows = [
                  ...e.currentTarget.querySelectorAll<HTMLElement>("input,a"),
                ];
                const i = rows.indexOf(e.target as HTMLElement);
                if (i === 0 && e.key === "Enter") rows[1]?.click();
                if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                  e.preventDefault();
                  rows[i + (e.key === "ArrowDown" ? 1 : -1)]?.focus();
                }
              }}
            >
              <input
                type="search"
                placeholder="Search commands, builds or folders"
                aria-label="Search builds"
                value={query}
                onChange={() => {}}
                onInput={(e) => setQuery(e.currentTarget.value)}
              />
              <div className="nav-matches">
                {actions.map(([name, command]) => (
                  <a key={command} href={"/workspace?command=" + command}>
                    <span>{name}</span><small>Workspace</small>
                  </a>
                ))}
                {matches?.length
                  ? matches.map((p) => {
                      const [tone, label] = (
                        STATUS as Record<string, string[]>
                      )[p.status] ?? ["info", p.status];
                      return (
                        <a key={p.id} href={"/p/" + encodeURIComponent(p.id)}>
                          <span>{projectName(p)}</span>
                          <span className={"pill " + tone}>{label}</span>
                        </a>
                      );
                    })
                  : projects === undefined
                    ? "Loading builds…"
                    : projects === null
                      ? "Builds unavailable. Try again."
                       : actions.length ? null : "No matching builds."}
              </div>
            </div>
          </div>
        </Dialog>
      )}
    </>
  );
}
