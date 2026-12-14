import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Button } from "@overbuilt/ui";
import { Icon } from "@overbuilt/icons";
import type { Project } from "@overbuilt/sdk";
import { STATUS, readableName } from "./ui.js";
import { RunControl } from "./RunControl";
import { live } from "./live";

type Build = Project & {
  updated: number;
  branch: string;
  priority: number;
  reason: string;
  cost: string;
};
export const builds = live<Build[]>([]);
function batchOf(p: Build) {
  return (
    p.branch?.match(/^lintel\/(batch-[\w-]+)\//)?.[1] ??
    p.branch?.match(/^lintel\/(ship-[\w-]+?)(?:-task-|$)/)?.[1]
  );
}
const filters: Record<string, (p: Build) => boolean> = {
  All: () => true,
  Attention: (p) => p.priority < 2,
  Running: (p) => p.status === "running",
  Paused: (p) => p.control?.action === "resume" || ["stopped", "waiting"].includes(p.status),
};
type View = {
  name: string;
  mode: string;
  query: string;
  batch: string;
  root: string;
  exclude: string;
  hours: number;
};
type Library = { views: View[]; startup: string };
const storageKey = "lintel.build-views.v1";
const empty: View = {
  name: "",
  mode: "All",
  query: "",
  batch: "",
  root: "",
  exclude: "",
  hours: 0,
};
function readLibrary(): Library {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || "null");
    if (
      Array.isArray(saved?.views) &&
      saved.views.every(
        (v: View) =>
          v &&
          Object.hasOwn(filters, v.mode) &&
          Object.entries(empty).every(
            ([k, value]) => typeof v[k as keyof View] === typeof value,
          ),
      )
    )
      return saved;
  } catch {
    /* Storage unavailable. */
  }
  return { views: [], startup: "" };
}
function matches(p: Build, v: View, now: number) {
  return (
    (!v.batch || batchOf(p) === v.batch) &&
    (!v.root || v.root === p.workspace) &&
    (!v.hours || p.updated >= now - v.hours * 3600) &&
    !v.exclude
      .split(",")
      .some(
        (part) =>
          part.trim() &&
          p.branch?.toLowerCase().includes(part.trim().toLowerCase()),
      ) &&
    [p.name, p.workspace, p.branch, p.id]
      .join(" ")
      .toLowerCase()
      .includes(v.query.trim().toLowerCase())
  );
}
export function BuildIndex() {
  const list = builds.useValue();
  const [library, setLibrary] = useState(readLibrary);
  const [view, setView] = useState<View>(() => {
    const batch = new URLSearchParams(location.search).get("batch");
    return batch
      ? { ...empty, batch }
      : (library.views.find((v) => v.name === library.startup) ?? empty);
  });
  const { mode, batch } = view;
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const roots = [...new Set(list.map((p) => p.workspace).filter(Boolean))];
  const saved = library.views.find((v) => v.name === view.name);
  const now = Date.now() / 1000;
  const updateView = (change: Partial<View>) =>
    setView((old) => ({ ...old, ...change }));
  function store(next: Library) {
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
      setLibrary(next);
      setError("");
      return true;
    } catch {
      setError("Unable to save views in this browser.");
      return false;
    }
  }
  function apply(next: View) {
    setView(next);
    setName("");
    setError("");
    if (search.current) search.current.value = next.query;
    history.replaceState(
      null,
      "",
      next.batch ? "/?batch=" + encodeURIComponent(next.batch) : "/",
    );
  }
  function save() {
    const next = { ...view, name: name.trim() };
    if (!next.name || library.views.some((v) => v.name === next.name)) {
      setError("Enter a unique view name.");
      return;
    }
    if (store({ ...library, views: [...library.views, next] })) apply(next);
  }
  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      const digit = e.code?.match(/^Digit([1-9])$/)?.[1] ?? e.key;
      if (
        !e.altKey ||
        e.metaKey ||
        e.ctrlKey ||
        e.shiftKey ||
        !/^[1-9]$/.test(digit) ||
        document.querySelector("dialog[open]") ||
        (e.target instanceof Element &&
          e.target.closest("input,textarea,select,[contenteditable]"))
      )
        return;
      const choice = library.views[Number(digit) - 1];
      if (choice) {
        e.preventDefault();
        apply(choice);
      }
    }
    document.addEventListener("keydown", shortcut);
    return () => document.removeEventListener("keydown", shortcut);
  }, [library]);
  const batches = Array.from(
    new Set([batch, ...list.map(batchOf)].filter(Boolean)),
  );
  const search = useRef<HTMLInputElement>(null);
  const results = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const input = search.current!;
    function update() {
      flushSync(() => updateView({ query: input.value }));
    }
    function focus(e: KeyboardEvent) {
      if (
        e.key !== "/" ||
        e.metaKey ||
        e.ctrlKey ||
        e.altKey ||
        document.querySelector("dialog[open]") ||
        /INPUT|TEXTAREA|SELECT/.test((e.target as Element).tagName)
      )
        return;
      e.preventDefault();
      input.focus();
      input.select();
    }
    input.addEventListener("input", update);
    document.addEventListener("keydown", focus);
    return () => {
      input.removeEventListener("input", update);
      document.removeEventListener("keydown", focus);
    };
  }, []);
  const found = list.filter((p) => matches(p, view, now));
  const rows = found
    .filter(filters[mode])
    .sort((a, b) => a.priority - b.priority);
  return (
    <section className="buildIndex" aria-label="Build overview">
      <div className="mission">
        <strong>Mission Control</strong>
        <span>
          {found.reduce((n, p) => n + p.passed, 0)} /{" "}
          {found.reduce((n, p) => n + p.milestones, 0)} milestones passed
        </span>
        {batches.length > 0 && (
          <select
            aria-label="Build batch"
            value={batch}
            onChange={(e) => {
              updateView({ batch: e.target.value });
              history.replaceState(
                null,
                "",
                e.target.value
                  ? "/?batch=" + encodeURIComponent(e.target.value)
                  : "/",
              );
            }}
          >
            <option value="">All batches</option>
            {batches.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        )}
      </div>
      <div className="indexTools">
        <div className="filters" role="group" aria-label="Filter builds">
          {Object.entries(filters).map(([key, test]) => (
            <Button
              key={key}
              aria-pressed={mode === key}
              onClick={() => flushSync(() => updateView({ mode: key }))}
            >
              {key}
              <b>{found.filter(test).length}</b>
            </Button>
          ))}
        </div>
        <input
          ref={search}
          defaultValue={view.query}
          type="search"
          placeholder="Find a build or folder"
          aria-label="Find a build or folder"
          onKeyDown={(e) => {
            if (e.key === "Enter") results.current?.querySelector("a")?.click();
          }}
        />
      </div>
      <details className="build-views">
        <summary>Saved views{saved ? ` · ${saved.name}` : ""}</summary>
        <div>
          <label>
            View
            <select
              value={view.name}
              onChange={(e) =>
                apply(
                  library.views.find((v) => v.name === e.target.value) ?? empty,
                )
              }
            >
              <option value="">Unsaved filters</option>
              {library.views.map((v, i) => (
                <option key={v.name} value={v.name}>
                  {i < 9 ? `⌥${i + 1} · ` : ""}
                  {v.name} (
                  {
                    list.filter((p) => matches(p, v, now) && filters[v.mode](p))
                      .length
                  }
                  ){library.startup === v.name ? " ★" : ""}
                </option>
              ))}
            </select>
          </label>
          <label>
            Repository
            <select
              value={view.root}
              onChange={(e) => updateView({ root: e.target.value })}
            >
              <option value="">All repositories</option>
              {[...new Set([...roots, ...(view.root ? [view.root] : [])])].map(
                (root) => (
                  <option key={root}>{root}</option>
                ),
              )}
            </select>
          </label>
          <label>
            Updated
            <select
              value={view.hours}
              onChange={(e) => updateView({ hours: Number(e.target.value) })}
            >
              <option value={0}>Any time</option>
              <option value={24}>Last 24 hours</option>
              <option value={168}>Last 7 days</option>
              <option value={720}>Last 30 days</option>
            </select>
          </label>
          <label>
            Exclude branches
            <input
              placeholder="docs, dependabot"
              value={view.exclude}
              onChange={(e) => updateView({ exclude: e.target.value })}
            />
          </label>
          <label>
            View name
            <input
              value={name}
              maxLength={60}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") save();
              }}
            />
          </label>
          <Button onClick={save}>{saved ? "Save a copy" : "Save view"}</Button>
          <Button onClick={() => apply(empty)}>Clear filters</Button>
          {saved && (
            <>
              <Button onClick={() => apply(saved)}>Reset edits</Button>
              <Button
                onClick={() =>
                  store({
                    ...library,
                    startup: library.startup === saved.name ? "" : saved.name,
                  })
                }
              >
                {library.startup === saved.name
                  ? "Remove default"
                  : "Make default"}
              </Button>
              <a
                download="build-view.json"
                href={
                  "data:application/json," +
                  encodeURIComponent(
                    JSON.stringify(
                      {
                        mode: saved.mode,
                        hours: saved.hours,
                        exclude: saved.exclude
                          .split(",")
                          .filter((x) => !/[\\/]/.test(x))
                          .join(","),
                        query: /[\\/]/.test(saved.query) ? "" : saved.query,
                      },
                      null,
                      2,
                    ),
                  )
                }
              >
                Export portable filters
              </a>
              <Button
                onClick={() => {
                  if (
                    store({
                      views: library.views.filter((v) => v !== saved),
                      startup:
                        library.startup === saved.name ? "" : library.startup,
                    })
                  )
                    apply(empty);
                }}
              >
                Delete view
              </Button>
            </>
          )}
        </div>
        {error && <p role="alert">{error}</p>}
      </details>
      {view.root && !roots.includes(view.root) && (
        <p role="status">
          Repository unavailable. Choose another in Saved views.
        </p>
      )}
      <div className="results" ref={results}>
        {rows.map((p) => {
          const action = p.asking
            ? "Answer question"
            : p.status === "yours"
              ? "Review build"
              : p.status === "failed"
                ? "Inspect failure"
                : "";
          const [tone, label] = p.asking
            ? ["warn", "question"]
            : ((STATUS as Record<string, string[]>)[p.status] ?? [
                "info",
                p.status,
              ]);
          return (
            <div className="build-result" key={p.id}>
            <a
              className="resultRow"
              data-attention={action ? p.status : ""}
              href={"/p/" + encodeURIComponent(p.id)}
              data-f={"result:" + p.id}
              title={p.workspace + " · " + p.branch}
            >
              <span className={"pill " + tone}>{label}</span>
              <b>{readableName(p.name)}</b>
              <span className="reason" title={p.reason}>
                {p.reason}
              </span>
              <span className="count">
                {p.passed} / {p.milestones} passed
              </span>
              <span className="cost">{p.cost}</span>
              <span className="openBuild">
                {action}
                <Icon name="disclose" />
              </span>
            </a>
            {p.control && <RunControl key={p.control.run + p.control.action} control={p.control} />}
            </div>
          );
        })}
      </div>
      <p className="noHits" hidden={!!rows.length}>
        {batch && !list.some((p) => batchOf(p) === batch) ? (
          <>
            Waiting for batch records.{" "}
            <a href="/workspace">Check Workspace chats</a>
          </>
        ) : (
          "No matching builds."
        )}
      </p>
    </section>
  );
}
