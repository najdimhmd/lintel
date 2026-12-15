import type React from "react";
import { createPortal } from "react-dom";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@overbuilt/ui";
import { Icon } from "@overbuilt/icons";
import { recent, Projects } from "./Conversation";
import {
  hue,
  customize,
  identity,
  projectLabel,
  useFolderInfo,
} from "./workspaces";
import { ThreadMenu, type MenuAt } from "./ThreadMenu";
import { ThreadPreview } from "./ThreadPreview";
import { ChatGroups, useChatGroups } from "./ChatGroups";
import type { Session } from "@overbuilt/sdk";

function age(seconds: number) {
  const minutes = Math.floor((Date.now() / 1000 - seconds) / 60);
  return minutes < 1
    ? "now"
    : minutes < 60
      ? minutes + "m"
      : minutes < 1440
        ? Math.floor(minutes / 60) + "h"
        : Math.floor(minutes / 1440) + "d";
}
const states: Record<string, string> = {
  running: "Working",
  queued: "Queued",
  pausing: "Pausing",
  stopped: "Stopped",
  stopping: "Stopping",
  failed: "Failed",
  waiting: "Waiting",
  question: "Answer needed",
  "Approval needed": "Approval needed",
  detached: "Running elsewhere",
  paused: "Paused",
  "over budget": "Over budget",
  "awaiting review": "Review needed",
  interrupted: "Interrupted",
};
function RenameField({
  session,
  done,
}: {
  session: Session;
  done: () => void;
}) {
  const { act } = recent.useValue();
  const [value, setValue] = useState(session.title);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    field.current?.focus();
    field.current?.select();
  }, []);
  const save = () => {
    const next = value.trim();
    if (next && next !== session.title) act?.(session.id, "rename", next);
    done();
  };
  return (
    <input
      ref={field}
      className="thread-rename"
      aria-label="Conversation name"
      value={value}
      maxLength={120}
      onChange={(e) => setValue(e.currentTarget.value)}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === "Enter") save();
        if (e.key === "Escape") done();
      }}
    />
  );
}
function Folder({
  path,
  name,
  rows,
  openMenu,
  renaming,
  setRenaming,
}: {
  path: string;
  name: string;
  rows: Session[];
  openMenu: (at: MenuAt) => void;
  renaming: string;
  setRenaming: (id: string) => void;
}) {
  const { sid, choose } = recent.useValue();
  const [expanded, expand] = useState(true);
  const current = rows.some((s) => s.id === sid);
  useEffect(() => {
    if (current) expand(true);
  }, [current, sid]);
  const label = identity.useValue().labels[path];
  return (
    <div className="project-group">
      <Button
        className="group-toggle"
        aria-expanded={expanded}
        title={path}
        onClick={() => expand(!expanded)}
      >
        <b
          style={
            { "--hue": hue(name), color: label?.color } as React.CSSProperties
          }
        >
          {label?.mark || name.slice(0, 2).toUpperCase()}
        </b>
        <span>{name}</span>
        {!expanded && rows.length}
        <Icon name={expanded ? "down" : "to"} />
      </Button>
      {expanded &&
        [...rows]
          .sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned))
          .map((s) =>
            renaming === s.id ? (
              <RenameField
                key={s.id}
                session={s}
                done={() => setRenaming("")}
              />
            ) : (
              <div
                className="thread-row"
                key={s.id}
                onContextMenu={(e) => {
                  e.preventDefault();
                  openMenu({ session: s, x: e.clientX, y: e.clientY });
                }}
                onDoubleClick={(e) =>
                  openMenu({ session: s, x: e.clientX, y: e.clientY })
                }
              >
                <Button
                  className="thread-link"
                  data-thread={s.id}
                  aria-current={s.id === sid}
                  onClick={() => choose(s.id)}
                >
                  {s.pinned && (
                    <span className="thread-pin" aria-label="Pinned">
                      ●
                    </span>
                  )}
                  <span>{s.title}</span>
                  {states[s.status] ? (
                    <em className="thread-state" data-state={s.status}>
                      {states[s.status]}
                    </em>
                  ) : (
                    s.updated && (
                      <time dateTime={new Date(s.updated * 1000).toISOString()}>
                        {age(s.updated)}
                      </time>
                    )
                  )}
                </Button>
                <button
                  type="button"
                  className="thread-more"
                  title="Conversation options"
                  aria-label={"Options for " + s.title}
                  aria-haspopup="menu"
                  onClick={(e) => {
                    const r = e.currentTarget.getBoundingClientRect();
                    openMenu({ session: s, x: r.left, y: r.bottom + 4 });
                  }}
                >
                  <svg
                    viewBox="0 0 24 24"
                    aria-hidden="true"
                    fill="currentColor"
                  >
                    <circle cx="6" cy="12" r="1.6" />
                    <circle cx="12" cy="12" r="1.6" />
                    <circle cx="18" cy="12" r="1.6" />
                  </svg>
                </button>
              </div>
            ),
          )}
    </div>
  );
}
export function Sidebar() {
  const {
    sessions,
    projects,
    sid,
    act,
    choose: openThread,
  } = recent.useValue();
  const snoozed = sessions
    .filter((s) => s.snoozed_until)
    .sort((a, b) => a.snoozed_until! - b.snoozed_until!);
  const due = sessions.filter((s) => s.reminder_due);
  const [filter, setFilter] = useState("");
  const [rowMenu, setRowMenu] = useState<MenuAt | null>(null);
  const [renaming, setRenaming] = useState("");
  const closeMenu = useCallback(() => setRowMenu(null), []);
  const [query, setQuery] = useState("");
  const menu = useRef<HTMLDivElement>(null),
    trigger = useRef<HTMLButtonElement>(null);
  const groups = new Map<string, Session[]>();
  const model = useChatGroups();
  const { pins, labels, compact } = identity.useValue();
  for (const session of sessions) {
    if (session.snoozed_until || model.groupOf(session)) continue;
    if (!groups.has(session.workspace)) groups.set(session.workspace, []);
    groups.get(session.workspace)!.push(session);
  }
  const paths = [
    ...new Set([
      ...pins,
      ...sessions.map((s) => s.workspace),
      ...projects.map((p) => p.workspace).filter(Boolean),
    ]),
  ];
  const info = useFolderInfo(paths);
  const matches = paths.filter((path) =>
    path.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const selected = paths.includes(filter) ? filter : "";
  useEffect(() => {
    setFilter("");
  }, [sid]);
  const choose = (path: string) => {
    setFilter(path);
    menu.current?.hidePopover();
  };
  return (
    <aside className="sidebar">
      <div className="side-actions">
        <Button id="jump">
          <Icon name="find" />
          Search
          <kbd />
        </Button>
        <Button
          ref={trigger}
          popoverTarget="folder-filter"
          title="Filter projects"
          aria-label="Filter projects"
          aria-pressed={!!selected}
        >
          <Icon name="folder" />
        </Button>
        <Button
          id="new-session"
          title="New conversation"
          aria-label="New conversation"
          data-workspace={selected}
        >
          <Icon name="edit" />
        </Button>
      </div>
      <div
        ref={menu}
        id="folder-filter"
        popover="auto"
        onToggle={(event) => {
          if (!event.currentTarget.matches(":popover-open")) return;
          const rect = trigger.current!.getBoundingClientRect();
          const el = event.currentTarget;
          el.style.left =
            Math.max(8, Math.min(rect.left, innerWidth - el.offsetWidth - 8)) +
            "px";
          el.style.top =
            Math.max(
              8,
              Math.min(rect.bottom + 4, innerHeight - el.offsetHeight - 8),
            ) + "px";
          setQuery("");
          el.querySelector("input")?.focus();
        }}
      >
        <label>
          <Icon name="find" />
          <input
            type="search"
            aria-label="Search projects"
            placeholder="Search projects…"
            value={query}
            onChange={(e) => setQuery(e.currentTarget.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && matches.length) choose(matches[0]);
            }}
          />
        </label>
        <Button
          id="add-project"
          aria-haspopup="dialog"
          aria-controls="project-guide"
        >
          <Icon name="plus" />
          Add project
        </Button>
        <Button aria-pressed={!selected} onClick={() => choose("")}>
          <Icon name="folder" />
          All projects
        </Button>
        {matches.map((path) => (
          <Button
            key={path}
            title={path}
            aria-pressed={path === selected}
            onClick={() => choose(path)}
          >
            <Icon name="folder" />
            <span>{projectLabel(path, paths)}</span>
          </Button>
        ))}
        {!matches.length && query && <p>No matching projects</p>}
      </div>
      <button id="browse-work" aria-expanded="false" aria-controls="work-list">
        Recent work
      </button>
      <div id="work-list">
        {pins.length > 0 && (
          <div className="project-pins">
            <button
              aria-pressed={compact}
              onClick={() => customize({ compact: !compact })}
            >
              {compact ? "Show all projects" : "Pins only"}
            </button>
            {pins.map((path, index) => {
              const running =
                sessions.filter(
                  (s) =>
                    s.workspace === path &&
                    ["running", "detached"].includes(s.status),
                ).length +
                projects.filter(
                  (p) =>
                    p.workspace === path &&
                    p.status === "running" &&
                    !p.id.startsWith("workspace-"),
                ).length;
              return (
                <button
                  key={path}
                  title={`${path} · Alt+↑ / ↓ to reorder`}
                  aria-pressed={selected === path}
                  onClick={() => choose(selected === path ? "" : path)}
                  onKeyDown={(e) => {
                    if (!e.altKey || !["ArrowUp", "ArrowDown"].includes(e.key))
                      return;
                    e.preventDefault();
                    const to = index + (e.key === "ArrowUp" ? -1 : 1);
                    if (to < 0 || to >= pins.length) return;
                    const next = pins.slice();
                    next.splice(index, 1);
                    next.splice(to, 0, path);
                    customize({ pins: next });
                  }}
                >
                  <b style={{ color: labels[path]?.color }}>
                    {labels[path]?.mark || "◆"}
                  </b>
                  <span>
                    {projectLabel(path, paths)}
                    {info[path]?.worktree ? " · Worktree" : ""}
                    {info[path]?.exists === false ? " · Missing" : ""}
                  </span>
                  <small>{running} running</small>
                </button>
              );
            })}
          </div>
        )}
        {selected && (
          <Button className="clear-filter" onClick={() => setFilter("")}>
            {selected.split("/").pop()}
            <Icon name="no" />
          </Button>
        )}
        <nav id="sessions" aria-label="Conversations" hidden={compact}>
          {!compact && (
            <ChatGroups
              model={model}
              root={selected}
              options={(session, x, y) => setRowMenu({ session, x, y })}
            />
          )}
          {due.length > 0 && (
            <details className="reminders">
              <summary>Reminders due ({due.length})</summary>
              {due.map((s) => (
                <button key={s.id} onClick={() => openThread?.(s.id)}>
                  {s.title}
                </button>
              ))}
              <button
                onClick={() => due.forEach((s) => act?.(s.id, "snooze", null))}
              >
                Dismiss all reminders
              </button>
            </details>
          )}
          {snoozed.length > 0 && (
            <details className="reminders">
              <summary>Snoozed ({snoozed.length})</summary>
              {snoozed.map((s) => (
                <div key={s.id}>
                  <button onClick={() => openThread?.(s.id)}>
                    {s.title}
                    <small>
                      {new Date(s.snoozed_until! * 1000).toLocaleString()}
                    </small>
                  </button>
                  <button
                    aria-label={`Options for ${s.title}`}
                    onClick={(e) => {
                      const rect = e.currentTarget.getBoundingClientRect();
                      setRowMenu({ session: s, x: rect.left, y: rect.bottom });
                    }}
                  >
                    •••
                  </button>
                </div>
              ))}
              {[...new Set(snoozed.map((s) => s.workspace))].map((path) => (
                <button
                  key={path}
                  title={path}
                  onClick={() =>
                    snoozed
                      .filter((s) => s.workspace === path)
                      .forEach((s) => act?.(s.id, "snooze", null))
                  }
                >
                  Unsnooze all in {path.split("/").pop()}
                </button>
              ))}
            </details>
          )}
          {[...groups].map(([path, rows]) =>
            (!compact || pins.includes(path)) &&
            (!selected || selected === path) ? (
              <Folder
                key={path}
                path={path}
                name={
                  projectLabel(path, paths) +
                  (info[path]?.worktree ? " · Worktree" : "")
                }
                rows={rows}
                openMenu={setRowMenu}
                renaming={renaming}
                setRenaming={setRenaming}
              />
            ) : null,
          )}
          {(!sessions.length ||
            (selected && !sessions.some((s) => s.workspace === selected))) && (
            <p className="empty-conversations">
              Your conversations will appear here.
            </p>
          )}
        </nav>
        <section
          className="sidebar-section sidebar-builds"
          hidden={
            compact ||
            !projects.some((p) => !selected || p.workspace === selected)
          }
        >
          <div className="sidebar-section-heading">
            <h3>Project builds</h3>
            <a href="/" className="view-all">
              View all
            </a>
          </div>
          <nav id="project-shortcuts" aria-label="Recent project builds">
            <Projects workspace={selected} />
          </nav>
        </section>
      </div>
      {!rowMenu && <ThreadPreview sessions={sessions}/>}
      {rowMenu &&
        createPortal(
          <ThreadMenu at={rowMenu} close={closeMenu} rename={setRenaming} />,
          document.body,
        )}
    </aside>
  );
}
