import { useEffect, useState } from "react";
import { Harness, type Project, type Session } from "@overbuilt/sdk";
import { live } from "./live";
import { recent } from "./Conversation";

const client = new Harness();
// Folders the user added by hand. Folders with conversations or builds are listed without being saved.
const KEY = "lintel.workspaces.v1";
function load(): string[] {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || "[]");
    return Array.isArray(saved) ? saved.filter((p) => typeof p === "string") : [];
  } catch {
    return [];
  }
}
const added = live<string[]>(load());
function store(next: string[]) {
  try {
    localStorage.setItem(KEY, JSON.stringify(next));
  } catch {}
  added.publish(next);
}
export function addWorkspace(path: string) {
  const clean = path.trim().replace(/(.)\/+$/, "$1");
  if (clean && !added.current().includes(clean))
    store([...added.current(), clean]);
}
export function removeWorkspace(path: string) {
  store(added.current().filter((p) => p !== path));
}

export type KnownWorkspace = {
  path: string;
  name: string;
  conversations: number;
  builds: number;
  updated: number;
  added: boolean;
};
export const folderName = (path: string) =>
  path.split("/").filter(Boolean).pop() || path;

// On pages without the workspace controller, fetch the listings once.
function useListings(enabled: boolean) {
  const shared = recent.useValue();
  const [fetched, setFetched] = useState<{
    sessions: Session[];
    projects: Project[];
  } | null>(null);
  const empty = !shared.sessions.length && !shared.projects.length;
  useEffect(() => {
    if (!enabled || !empty) return;
    let active = true;
    Promise.all([
      fetch("/api/workspace")
        .then((r) => (r.ok ? r.json() : { sessions: [] }))
        .catch(() => ({ sessions: [] })),
      client.projects().catch(() => ({ projects: [] })),
    ]).then(([w, p]) => {
      if (active)
        setFetched({ sessions: w.sessions ?? [], projects: p.projects ?? [] });
    });
    return () => {
      active = false;
    };
  }, [enabled, empty]);
  return empty && fetched ? fetched : shared;
}

export function useKnownWorkspaces(enabled = true): KnownWorkspace[] {
  const { sessions, projects } = useListings(enabled);
  const manual = added.useValue();
  const map = new Map<string, KnownWorkspace>();
  const entry = (path: string) => {
    if (!map.has(path))
      map.set(path, {
        path,
        name: folderName(path),
        conversations: 0,
        builds: 0,
        updated: 0,
        added: false,
      });
    return map.get(path)!;
  };
  for (const s of sessions)
    if (s.workspace) {
      const w = entry(s.workspace);
      w.conversations++;
      w.updated = Math.max(w.updated, s.updated ?? 0);
    }
  for (const p of projects as (Project & { updated?: number })[])
    if (p.workspace) {
      const w = entry(p.workspace);
      w.builds++;
      w.updated = Math.max(w.updated, p.updated ?? 0);
    }
  for (const path of manual) entry(path).added = true;
  return [...map.values()].sort(
    (a, b) => b.updated - a.updated || a.name.localeCompare(b.name),
  );
}

export function startConversationIn(path: string) {
  const button = document.getElementById("new-session");
  if (button) {
    const previous = button.dataset.workspace ?? "";
    button.dataset.workspace = path;
    button.click();
    button.dataset.workspace = previous;
  } else location.href = "/workspace";
}

export function hue(name: string) {
  let h = 0;
  for (const c of name) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}
