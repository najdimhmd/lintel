import { useEffect, useRef, useState } from "react";
import { Button } from "@overbuilt/ui";
import { Icon } from "@overbuilt/icons";
import { recent, Projects } from "./Conversation";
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
function Folder({ path, rows }: { path: string; rows: Session[] }) {
  const { sid, choose } = recent.useValue();
  const [expanded, expand] = useState(true);
  const current = rows.some((s) => s.id === sid);
  useEffect(() => {
    if (current) expand(true);
  }, [current, sid]);
  const name = path.split("/").filter(Boolean).pop() || path;
  return (
    <div className="project-group">
      <Button
        className="group-toggle"
        aria-expanded={expanded}
        title={path}
        onClick={() => expand(!expanded)}
      >
        <b>{name.slice(0, 2).toUpperCase()}</b>
        <span>{name}</span>
        {!expanded && rows.length}
        <Icon name={expanded ? "down" : "to"} />
      </Button>
      {expanded &&
        rows.map((s) => (
          <Button
            className="thread-link"
            key={s.id}
            title={s.title + " · " + path}
            aria-current={s.id === sid}
            onClick={() => choose(s.id)}
          >
            <span>{s.title}</span>
            {s.updated && (
              <time dateTime={new Date(s.updated * 1000).toISOString()}>
                {age(s.updated)}
              </time>
            )}
            <small>
              <Icon name="display" /> {s.status}
            </small>
          </Button>
        ))}
    </div>
  );
}
export function Sidebar() {
  const { sessions, projects, sid } = recent.useValue();
  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  const menu = useRef<HTMLDivElement>(null),
    trigger = useRef<HTMLButtonElement>(null);
  const groups = new Map<string, Session[]>();
  for (const session of sessions) {
    if (!groups.has(session.workspace)) groups.set(session.workspace, []);
    groups.get(session.workspace)!.push(session);
  }
  const paths = [
    ...new Set([
      ...groups.keys(),
      ...projects.map((p) => p.workspace).filter(Boolean),
    ]),
  ];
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
        <Button id="add-project" onClick={() => menu.current?.hidePopover()}>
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
            <span>{path.split("/").pop() || path}</span>
          </Button>
        ))}
        {!matches.length && query && <p>No matching projects</p>}
      </div>
      <button id="browse-work" aria-expanded="false" aria-controls="work-list">
        Recent work
      </button>
      <div id="work-list">
        {selected && (
          <Button className="clear-filter" onClick={() => setFilter("")}>
            {selected.split("/").pop()}
            <Icon name="no" />
          </Button>
        )}
        <nav id="sessions" aria-label="Conversations">
          {[...groups].map(([path, rows]) =>
            !selected || selected === path ? (
              <Folder key={path} path={path} rows={rows} />
            ) : null,
          )}
          {(!sessions.length || (selected && !groups.has(selected))) && (
            <p className="empty-conversations">No conversations yet</p>
          )}
        </nav>
        <section className="sidebar-section sidebar-builds">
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
    </aside>
  );
}
