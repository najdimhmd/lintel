import { Harness } from "@overbuilt/sdk";

const pref = "lintel.notifications";
const api = new Harness();
type Item = {
  workspace?: string;
  delivery_id?: string;
  failed_turn?: string;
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
  ["passed", "Build finished"],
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
    return (
      localStorage.getItem(pref) === "on" &&
      typeof Notification === "function" &&
      Notification.permission === "granted"
    );
  } catch {
    return false;
  }
}

export async function toggleAlerts() {
  const enable = !alertsEnabled();
  if (
    enable &&
    (typeof Notification !== "function" ||
      (await Notification.requestPermission()) !== "granted")
  ) {
    throw new Error("Allow notifications for this site to get build alerts.");
  }
  localStorage.setItem(pref, enable ? "on" : "off");
  window.dispatchEvent(new Event("lintel-alerts"));
  return enable;
}

export const inboxKey = "lintel.alert-inbox.v1";
export const quietKey = (path: string) => "lintel.quiet." + path;
type Entry = { key: string; label: string; url: string; time: number };
export function inbox(): Entry[] {
  try {
    const rows = JSON.parse(localStorage.getItem(inboxKey) || "[]");
    return rows.filter((e: Entry) => /^\/(workspace\?|p\/)/.test(e.url));
  } catch {
    return [];
  }
}
export function acknowledge(key: string) {
  localStorage.setItem(
    inboxKey,
    JSON.stringify(inbox().filter((row) => row.key !== key)),
  );
  window.dispatchEvent(new Event("lintel-inbox"));
}
function quiet(path: string) {
  const [start, end] = (localStorage.getItem(quietKey(path)) || "").split(",");
  const now = new Date().toTimeString().slice(0, 5);
  return (
    start &&
    end &&
    (start > end ? now >= start || now < end : now >= start && now < end)
  );
}
let audio: AudioContext | undefined;
export function chime(kind: string) {
  if (!window.AudioContext) return;
  audio ??= new AudioContext();
  void audio.resume();
  const note = audio.createOscillator(),
    volume = audio.createGain();
  note.frequency.value = kind === "approval" ? 880 : 523;
  volume.gain.value = 0.08;
  volume.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + 0.35);
  note.connect(volume).connect(audio.destination);
  note.start();
  note.stop(audio.currentTime + 0.36);
}
export function watchAlerts() {
  try {
    localStorage.getItem(pref);
  } catch {
    return;
  }
  const visibleKey = "lintel.visible." + crypto.randomUUID();
  function visible() {
    const id = document.body.dataset.activeSession;
    if (!document.hidden && id)
      localStorage.setItem(
        visibleKey,
        JSON.stringify({ id, time: Date.now() }),
      );
    else localStorage.removeItem(visibleKey);
  }
  const clear = () => localStorage.removeItem(visibleKey);
  const heartbeat = window.setInterval(visible, 5000);
  document.addEventListener("visibilitychange", visible);
  window.addEventListener("pagehide", clear);
  const previous = new Map<string, string>();
  const since = Date.now() / 1000;
  function update(items: Item[], sessions: boolean) {
    visible();
    const groups = new Map<string, Item[]>();
    for (const item of items) {
      if (!sessions && item.id.startsWith("workspace-")) continue;
      const status = item.asking ? "Approval needed" : item.status;
      const key = (sessions ? "chat:" : "build:") + item.id;
      const last = previous.get(key);
      previous.set(key, status);
      const label = outcomes.get(status);
      if (
        !label ||
        item.snoozed_until ||
        last === status ||
        (!last && !(item.updated > since))
      )
        continue;
      const group =
        label === "Build finished"
          ? JSON.stringify([
              item.workspace,
              item.delivery_id || item.workspace || key,
            ])
          : key;
      const batch = groups.get(group) || [];
      batch.push(item);
      groups.set(group, batch);
    }
    for (const batch of groups.values()) {
      const send = () => {
        const seen = Object.keys(localStorage)
          .filter((k) => k.startsWith("lintel.visible."))
          .map((k) => {
            try {
              const v = JSON.parse(localStorage.getItem(k)!);
              if (Date.now() - v.time < 15000) return v.id;
            } catch {}
          });
        const fresh = batch.filter((item) => {
          const key =
            "lintel.last-alert." + (sessions ? "chat:" : "build:") + item.id;
          const stamp = JSON.stringify([
            item.updated,
            item.status,
            item.failed_turn,
            !!item.asking,
          ]);
          if (localStorage.getItem(key) === stamp) return false;
          localStorage.setItem(key, stamp);
          return !(
            sessions &&
            seen.includes(item.id) &&
            outcomes.get(item.status) === "Build finished"
          );
        });
        if (!fresh.length) return;
        const first = fresh[0];
        const title =
          fresh.length > 1
            ? `${fresh.length} builds finished`
            : outcomes.get(first.asking ? "Approval needed" : first.status)!;
        const entries = fresh.map((item) => ({
          key: crypto.randomUUID(),
          time: Date.now(),
          label: `${title} · ${item.title || item.name || "Lintel"}`,
          url:
            (sessions ? "/workspace?session=" : "/p/") +
            encodeURIComponent(item.id) +
            (item.failed_turn
              ? "&turn=" + encodeURIComponent(item.failed_turn)
              : ""),
        }));
        localStorage.setItem(
          inboxKey,
          JSON.stringify([...entries, ...inbox()]),
        );
        window.dispatchEvent(new Event("lintel-inbox"));
        if (quiet(first.workspace || "")) return;
        if (title === "Build failed") {
          window.dispatchEvent(
            new CustomEvent("lintel-failure", { detail: entries[0].label }),
          );
          localStorage.setItem(
            "lintel.last-failure",
            JSON.stringify(entries[0]),
          );
        }
        if (!alertsEnabled()) return;
        const sound =
          first.asking || first.status === "Approval needed"
            ? "approval"
            : title.includes("finished")
              ? "completion"
              : "";
        if (sound && localStorage.getItem("lintel.sound." + sound) === "on")
          chime(sound);
        try {
          const alert = new Notification("Lintel", {
            body: fresh.length > 1 ? title : "New activity",
            tag: "lintel:" + entries[0].key,
            silent: !!sound,
          });
          alert.onclick = () => {
            window.focus();
            location.assign(
              fresh.length > 1 ? "/workspace?command=alerts" : entries[0].url,
            );
            alert.close();
          };
        } catch {
          /* The inbox remains available. */
        }
      };
      if (navigator.locks) void navigator.locks.request(inboxKey, send);
      else send();
    }
  }
  const sessions = (e: Event) => update((e as CustomEvent).detail, true);
  window.addEventListener("lintel-sessions", sessions);
  let stopped = false;
  let generation = 0;
  let timer: number | undefined;
  function start() {
    const current = ++generation;
    window.clearTimeout(timer);
    if (!alertsEnabled()) return;
    async function poll() {
      if (stopped || current !== generation || !alertsEnabled()) return;
      const data = await Promise.allSettled([
        api.request<{ sessions: Item[] }>("/api/workspace"),
        api.request<{ projects: Item[] }>("/api/projects"),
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
  const sync = (e: StorageEvent) => {
    if (e.key === pref) start();
  };
  start();
  window.addEventListener("lintel-alerts", start);
  window.addEventListener("storage", sync);
  return () => {
    stopped = true;
    clearInterval(heartbeat);
    clear();
    document.removeEventListener("visibilitychange", visible);
    window.removeEventListener("pagehide", clear);
    window.removeEventListener("lintel-sessions", sessions);
    window.clearTimeout(timer);
    window.removeEventListener("lintel-alerts", start);
    window.removeEventListener("storage", sync);
  };
}
