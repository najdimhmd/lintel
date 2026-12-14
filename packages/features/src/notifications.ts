import { Harness } from "@overbuilt/sdk";

const pref = "lintel.notifications";
const api = new Harness();
type Item = {
  snoozed_until?: number;
  id: string;
  title?: string;
  name?: string;
  status: string;
  updated: number;
  asking?: unknown;
};
const outcomes = new Map([
  ["completed", "Build finished"],
  ["done", "Build finished"],
  ["Approval needed", "Approval needed"],
  ["yours", "Checkpoint ready"],
  ["awaiting review", "Checkpoint ready"],
  ["over budget", "Budget reached"],
  ["failed", "Build failed"],
  ["paused", "Build paused"],
  ["stopped", "Build stopped"],
  ["interrupted", "Build interrupted"],
]);

export function alertsEnabled() {
  try {
    return localStorage.getItem(pref) === "on" &&
      typeof Notification === "function" && Notification.permission === "granted";
  } catch {
    return false;
  }
}

export async function toggleAlerts() {
  const enable = !alertsEnabled();
  if (enable && (typeof Notification !== "function" ||
      await Notification.requestPermission() !== "granted")) {
    throw new Error("Allow notifications for this site to get build alerts.");
  }
  localStorage.setItem(pref, enable ? "on" : "off");
  window.dispatchEvent(new Event("lintel-alerts"));
  return enable;
}

export function watchAlerts() {
  let stopped = false;
  let generation = 0;
  let timer: number | undefined;
  function start() {
    const current = ++generation;
    window.clearTimeout(timer);
    if (!alertsEnabled()) return;
    const previous = new Map<string, string>();
    const since = Date.now() / 1000;
    function update(items: Item[], sessions: boolean) {
      for (const item of items) {
        if (!sessions && item.id.startsWith("workspace-")) continue;
        const status = item.asking ? "Approval needed" : item.status;
        const key = (sessions ? "chat:" : "build:") + item.id;
        const last = previous.get(key);
        previous.set(key, status);
        if (item.snoozed_until) continue;
        const label = outcomes.get(status);
        if (!label || last === status || (!last && !(item.updated > since))) continue;
        const url = (sessions ? "/workspace?session=" : "/p/") + encodeURIComponent(item.id);
        let alert: Notification;
        try {
          alert = new Notification(label, {
            body: item.title || item.name || "Lintel",
            tag: "lintel:" + key,
          });
        } catch {
          // Some mobile browsers only support notifications from a service worker.
          continue;
        }
        alert.onclick = () => {
          window.focus();
          location.assign(url);
          alert.close();
        };
      }
    }
    async function poll() {
      if (stopped || current !== generation || !alertsEnabled()) return;
      const data = await Promise.allSettled([
        api.request<{sessions: Item[]}>("/api/workspace"),
        api.request<{projects: Item[]}>("/api/projects"),
      ]);
      if (stopped || current !== generation || !alertsEnabled()) return;
      try {
        const [chats, builds] = data;
        if (chats.status === "fulfilled") update(chats.value.sessions, true);
        if (builds.status === "fulfilled") update(builds.value.projects, false);
      } finally {
        timer = window.setTimeout(poll, 5000);
      }
    }
    void poll();
  }
  const sync = (e: StorageEvent) => { if (e.key === pref) start(); };
  start();
  window.addEventListener("lintel-alerts", start);
  window.addEventListener("storage", sync);
  return () => {
    stopped = true;
    window.clearTimeout(timer);
    window.removeEventListener("lintel-alerts", start);
    window.removeEventListener("storage", sync);
  };
}
