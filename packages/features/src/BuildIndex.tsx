import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Button } from "@overbuilt/ui";
import { Icon } from "@overbuilt/icons";
import type { Project } from "@overbuilt/sdk";
import { STATUS, readableName } from "./ui.js";
import { RunControl } from "./RunControl";
import { live } from "./live";

type Build = Project & {
  branch: string;
  priority: number;
  reason: string;
  cost: string;
};
export const builds = live<Build[]>([]);
function batchOf(p: Build) {
  return p.branch?.match(/^lintel\/(batch-[\w-]+)\//)?.[1]
    ?? p.branch?.match(/^lintel\/(ship-[\w-]+?)(?:-task-|$)/)?.[1];
}
const filters: Record<string, (p: Build) => boolean> = {
  All: () => true,
  Attention: (p) => p.priority < 2,
  Running: (p) => p.status === "running",
  Paused: (p) => p.control?.action === "resume" || ["stopped", "waiting"].includes(p.status),
};
export function BuildIndex() {
  const list = builds.useValue();
  const [mode, setMode] = useState("All");
  const [query, setQuery] = useState("");
  const [batch, setBatch] = useState(() => new URLSearchParams(location.search).get("batch") || "");
  const batches = Array.from(new Set([batch, ...list.map(batchOf)].filter(Boolean)));
  const search = useRef<HTMLInputElement>(null);
  const results = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const input = search.current!;
    function update() {
      flushSync(() => setQuery(input.value.trim().toLowerCase()));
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
  const found = list.filter((p) => (!batch || batchOf(p) === batch) &&
    [p.name, p.workspace, p.branch, p.id]
      .join(" ")
      .toLowerCase()
      .includes(query),
  );
  const rows = found
    .filter(filters[mode])
    .sort((a, b) => a.priority - b.priority);
  return (
    <section className="buildIndex" aria-label="Build overview">
      <div className="mission">
        <strong>Mission Control</strong>
        <span>{found.reduce((n,p) => n + p.passed, 0)} / {found.reduce((n,p) => n + p.milestones, 0)} milestones passed</span>
        {batches.length > 0 && (
          <select aria-label="Build batch" value={batch} onChange={e => {
            setBatch(e.target.value);
            history.replaceState(null, "", e.target.value ? "/?batch=" + encodeURIComponent(e.target.value) : "/");
          }}>
            <option value="">All batches</option>
            {batches.map(id => <option key={id} value={id}>{id}</option>)}
          </select>
        )}
      </div>
      <div className="indexTools">
        <div className="filters" role="group" aria-label="Filter builds">
          {Object.entries(filters).map(([key, test]) => (
            <Button
              key={key}
              aria-pressed={mode === key}
              onClick={() => flushSync(() => setMode(key))}
            >
              {key}
              <b>{found.filter(test).length}</b>
            </Button>
          ))}
        </div>
        <input
          ref={search}
          type="search"
          placeholder="Find a build or folder"
          aria-label="Find a build or folder"
          onKeyDown={(e) => {
            if (e.key === "Enter") results.current?.querySelector("a")?.click();
          }}
        />
      </div>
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
        {batch && !list.some(p => batchOf(p) === batch) ?
          <>Waiting for batch records. <a href="/workspace">Check Workspace chats</a></> : "No matching builds."}
      </p>
    </section>
  );
}
