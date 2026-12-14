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
    return Array.isArray(saved)
      ? saved.filter((p) => typeof p === "string")
      : [];
  } catch {
    return [];
  }
}
const added = live<string[]>(load());
type Identity = { mark?: string; color?: string };
type Preferences = {
  pins: string[];
  labels: Record<string, Identity>;
  compact: boolean;
};
const identityKey = "lintel.project-identity.v1";
function identities(): Preferences {
  try {
    const data = JSON.parse(localStorage.getItem(identityKey) || "null");
    if (Array.isArray(data?.pins) && data.labels) return data;
  } catch {
    /* Use defaults. */
  }
  return { pins: [], labels: {}, compact: false };
}
export const identity = live<Preferences>(identities());
export function customize(change: Partial<Preferences>) {
  const value = { ...identity.current(), ...change };
  if (!value.pins.length) value.compact = false;
  localStorage.setItem(identityKey, JSON.stringify(value));
  identity.publish(value);
}
export function projectLabel(path: string, paths: string[]) {
  const parts = path.split("/").filter(Boolean);
  for (let n = 1; n <= parts.length; n++) {
    const suffix = parts.slice(-n).join("/");
    if (
      !paths.some(
        (other) =>
          other !== path && (other === suffix || other.endsWith("/" + suffix)),
      )
    )
      return suffix;
  }
  return path;
}
export function useFolderInfo(paths: string[]) {
  const [info, setInfo] = useState<
    Record<string, { exists: boolean; worktree: boolean }>
  >({});
  const signature = JSON.stringify([...new Set(paths)].sort());
  useEffect(() => {
    let active = true;
    if (signature === "[]") return;
    client
      .request<{ token: string }>("/api/workspace")
      .then(({ token }) =>
        client.request<typeof info>(
          "/api/workspace/folders",
          { paths: JSON.parse(signature) },
          token,
        ),
      )
      .then((value) => {
        if (active) setInfo(value);
      })
      .catch(() => {
        if (active) setInfo({});
      });
    return () => {
      active = false;
    };
  }, [signature]);
  return info;
}
export async function relink(from: string, to: string) {
  const path = to.trim().replace(/(.)\/+$/, "$1");
  const { token } = await client.request<{ token: string }>("/api/workspace");
  const result = await client.request<Record<string, { exists: boolean }>>(
    "/api/workspace/folders",
    { paths: [path] },
    token,
  );
  if (!result[path]?.exists) throw Error("Choose an existing directory.");
  const { pins, labels } = identity.current();
  const next = { ...labels, [path]: labels[from] ?? labels[path] ?? {} };
  delete next[from];
  customize({
    pins: [...new Set(pins.map((p) => (p === from ? path : p)))],
    labels: next,
  });
  removeWorkspace(from);
  addWorkspace(path);
}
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
  const { pins } = identity.useValue();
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
  for (const path of pins) entry(path);
  const paths = [...map.keys()];
  for (const item of map.values()) item.name = projectLabel(item.path, paths);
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
