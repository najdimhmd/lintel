import { inspectorOpen, panel } from "./workspaceState";
import type { Session } from "@overbuilt/sdk";

const storage = "lintel.closed-views.v1";
type Entry = {
  key: string;
  sid: string;
  view: string;
  time: number;
  split: string;
  hunk: string;
  filter: string;
  run: string;
};
const field = (id: string) => document.getElementById(id) as HTMLInputElement;
function read(): Entry[] {
  try {
    const data = JSON.parse(localStorage.getItem(storage) || "[]");
    return Array.isArray(data)
      ? data
          .filter(
            (row) =>
              row &&
              ["preview", "changes", "workspace", "logs"].includes(row.view) &&
              /^[a-f0-9]{32}$/.test(row.sid),
          )
          .slice(0, 30)
      : [];
  } catch {
    return [];
  }
}
function save(entries: Entry[]) {
  try {
    localStorage.setItem(storage, JSON.stringify(entries.slice(0, 30)));
  } catch {
    /* optional history */
  }
}
function split(value: string) {
  const percent = Math.min(70, Math.max(30, Number(value) || 50));
  field("panel-width").value = String(percent);
  document
    .querySelector<HTMLElement>(".working-area")
    ?.style.setProperty("--panel-width", percent + "%");
}
export function setupViews(
  session: () => string,
  sessions: () => Session[],
  setView: (name: string) => void,
  notice: (text: string) => void,
) {
  const logs = location.pathname === "/logs";
  const dialog = document.getElementById("closed-views") as HTMLDialogElement;
  const active = () =>
    read().filter((entry) => sessions().some((s) => s.id === entry.sid));
  function record() {
    const sid = session();
    if (!sid || !sessions().some((s) => s.id === sid)) return;
    const view = logs ? "logs" : panel.current();
    if (view === "preview" && field("private-preview").checked) {
      save(read().filter((e) => e.sid !== sid || e.view !== view));
      return;
    }
    const next = {
      key: crypto.randomUUID(),
      sid,
      view,
      time: Date.now(),
      split: field("panel-width").value,
      hunk: view === "changes" ? field("diff-hunk").value : "",
      filter: logs ? field("log-filter").value : "",
      run: logs ? field("log-run").value : "",
    };
    save([next, ...read().filter((e) => e.sid !== sid || e.view !== view)]);
  }
  if (logs) window.addEventListener("pagehide", record);
  else
    inspectorOpen.subscribe(() => {
      if (!inspectorOpen.current()) record();
    });
  field("panel-width").oninput = (event) =>
    split((event.target as HTMLInputElement).value);
  const restore = (entry: Entry) => {
    if (entry.view === "logs") {
      const select = field("log-run") as unknown as HTMLSelectElement;
      if ([...select.options].some((o) => o.value === entry.run)) {
        select.value = entry.run;
        select.dispatchEvent(new Event("change"));
      }
      field("log-filter").value = entry.filter;
      field("log-filter").dispatchEvent(new Event("input"));
    } else {
      split(entry.split);
      inspectorOpen.publish(true);
      field("diff-hunk").dataset.restore = entry.hunk;
      setView(entry.view);
    }
    save(read().filter((e) => e.key !== entry.key));
  };
  function reopen(entry: Entry, newWindow = false) {
    dialog.close();
    if (
      !newWindow &&
      entry.sid === session() &&
      (entry.view === "logs") === logs
    )
      return restore(entry);
    const url = `/${entry.view === "logs" ? "logs" : "workspace"}?session=${entry.sid}&reopen=${encodeURIComponent(entry.key)}`;
    if (newWindow) window.open(url, "_blank", "noopener");
    else location.assign(url);
  }
  document.addEventListener("keydown", (event) => {
    if (
      !(event.ctrlKey || event.metaKey) ||
      !event.shiftKey ||
      event.key.toLowerCase() !== "y" ||
      document.querySelector("dialog[open]")
    )
      return;
    event.preventDefault();
    const last = active().find((e) => e.view === "preview");
    if (last) reopen(last);
    else notice("No closed previews.");
  });
  function show() {
    const list = field("closed-list");
    list.replaceChildren();
    for (const entry of active()) {
      const target = sessions().find((s) => s.id === entry.sid)!;
      const row = document.createElement("div");
      const open = document.createElement("button");
      open.textContent = `${entry.view} · ${target.title} · ${new Date(entry.time).toLocaleString()}`;
      open.onclick = () => reopen(entry);
      const pop = document.createElement("button");
      pop.textContent = "New window";
      pop.onclick = () => reopen(entry, true);
      row.append(open, pop);
      list.append(row);
    }
    if (!list.children.length) list.textContent = "No recently closed views.";
    const root = sessions().find((s) => s.id === session())?.workspace;
    field("clear-views").disabled = !root;
    field("clear-views").onclick = () => {
      save(
        active().filter(
          (entry) =>
            sessions().find((s) => s.id === entry.sid)?.workspace !== root,
        ),
      );
      show();
    };
    if (!dialog.open) dialog.showModal();
  }
  function init() {
    const params = new URL(location.href);
    const key = params.searchParams.get("reopen");
    const entry = active().find(
      (e) =>
        e.key === key && e.sid === session() && (e.view === "logs") === logs,
    );
    if (entry) restore(entry);
    if (key) {
      params.searchParams.delete("reopen");
      history.replaceState(null, "", params);
    }
  }
  return { show, init };
}
export function displayChanges(text: string) {
  const output = document.getElementById("changes-output")!;
  const picker = document.getElementById("diff-hunk") as HTMLSelectElement;
  const current = picker.dataset.restore || picker.value;
  delete picker.dataset.restore;
  output.replaceChildren();
  picker.replaceChildren(new Option("Jump to hunk", ""));
  let file = "";
  const anchors = new Map<string, HTMLElement>();
  for (const chunk of text.split(/(?=^diff --git |^@@ )/m)) {
    if (chunk.startsWith("diff --git "))
      file = chunk.split("\n", 1)[0].split(" b/").at(-1) ?? "";
    const block = document.createElement("span");
    block.textContent = chunk;
    if (chunk.startsWith("@@ ")) {
      const label = file + " " + chunk.split("\n", 1)[0];
      picker.add(new Option(label, label));
      anchors.set(label, block);
    }
    output.append(block);
  }
  picker.hidden = !anchors.size;
  function jump() {
    for (const [key, node] of anchors)
      node.classList.toggle("selected-hunk", key === picker.value);
    anchors.get(picker.value)?.scrollIntoView({ block: "nearest" });
  }
  picker.onchange = jump;
  if (anchors.has(current)) {
    picker.value = current;
    jump();
  }
}
