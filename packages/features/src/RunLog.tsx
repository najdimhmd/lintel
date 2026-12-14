import { useEffect, useState } from "react";

// What the agent did between a message and its reply, read from the run's recorded events.
type Event = {
  type: string;
  name?: string;
  arguments?: Record<string, unknown> | string;
  reasoning?: string;
  tool_calls?: unknown[];
  is_error?: boolean;
  permission_denied?: boolean;
  call_id?: string;
};
type Call = { name: string; detail: string; failed: boolean; denied?: boolean; pending: boolean; id?: string };
type Item =
  | { kind: "thought"; text: string }
  | { kind: "tools"; calls: Call[] };

const cache = new Map<string, Event[]>();

const kinds: [RegExp, string, string][] = [
  [/^(bash|shell|run|terminal|exec)/, "command", "Ran"],
  [/^read/, "file", "Read"],
  [/^(write|edit|create|patch|apply)/, "file", "Edited"],
  [/^(glob|list|grep|search|find)/, "search", "Searched"],
  [/^(web|fetch|browse|http)/, "page", "Fetched"],
];
function verb(name: string) {
  return kinds.find(([re]) => re.test(name)) ?? [/./, "tool call", "Used"];
}
function summary(calls: Call[]) {
  const groups: { act: string; noun: string; n: number }[] = [];
  for (const c of calls) {
    const [, noun, action] = verb(c.name);
    const act = c.denied ? "Blocked" : c.pending ? "Requested" : action;
    const group = groups.find((g) => g.act === act && g.noun === noun);
    if (group) group.n++;
    else groups.push({ act, noun, n: 1 });
  }
  const phrases = groups.map(({ act, noun, n }, i) => {
    const plural = n === 1 ? noun : noun === "search" ? "searches" : noun + "s";
    return (i ? act.toLowerCase() : act) + " " + n + " " + plural;
  });
  const text =
    phrases.length > 1 ? phrases.slice(0, -1).join(", ") + " and " + phrases.at(-1) : phrases[0];
  const failed = calls.filter((c) => c.failed && !c.denied).length;
  return text + (failed ? " · " + failed + " failed" : "");
}
function detail(args: Event["arguments"]) {
  const value = typeof args === "string" ? (() => { try { return JSON.parse(args); } catch { return { value: args }; } })() : args ?? {};
  const pick = ["command", "path", "file_path", "pattern", "query", "url"].map((k) => value[k]).find((v) => typeof v === "string");
  return String(pick ?? Object.values(value).find((v) => typeof v === "string") ?? "");
}
function timeline(events: Event[]): Item[] {
  const items: Item[] = [];
  const byId = new Map<string, Call>();
  for (const e of events) {
    if (e.type === "model_call" && e.tool_calls && (e.tool_calls as unknown[]).length && e.reasoning?.trim())
      items.push({ kind: "thought", text: e.reasoning.trim() });
    else if (e.type === "tool_start") {
      const call: Call = { name: e.name || "tool", detail: detail(e.arguments), failed: false, pending: true, id: e.call_id };
      if (e.call_id) byId.set(e.call_id, call);
      const last = items.at(-1);
      if (last?.kind === "tools") last.calls.push(call);
      else items.push({ kind: "tools", calls: [call] });
    } else if (e.type === "tool_result" && e.call_id && byId.has(e.call_id)) {
      const call = byId.get(e.call_id)!;
      call.pending = false;
      call.denied = e.permission_denied === true;
      call.failed = String(e.is_error) === "true";
    }
  }
  return items;
}

const glyph = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
);
const brain = glyph("M12 5a3 3 0 1 0-6 .1 4 4 0 0 0-2.5 5.8 4 4 0 0 0 .6 6.6A4 4 0 1 0 12 18zM12 5a3 3 0 1 1 6 .1 4 4 0 0 1 2.5 5.8 4 4 0 0 1-.6 6.6A4 4 0 1 1 12 18zM12 5v13");
const wrench = glyph("M14.7 6.3a4 4 0 0 0-5.4 5.4L4 17l3 3 5.3-5.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z");
const chevron = glyph("M9 6l6 6-6 6");

function Tools({ calls }: { calls: Call[] }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="run-item run-tools" data-open={open}>
      <button type="button" className="run-row" aria-expanded={open} onClick={() => setOpen(!open)}>
        {wrench}
        <span>{summary(calls)}</span>
        <i className="run-chevron">{chevron}</i>
      </button>
      {open && (
        <ul className="run-calls">
          {calls.map((c, i) => (
            <li key={i} data-failed={c.failed}>
              <b>{c.denied ? "Blocked · " : ""}{c.name}</b>
              <code title={c.detail}>{c.detail}</code>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function RunLog({ sid, run, running }: { sid: string; run: string; running: boolean }) {
  const key = sid + "/" + run;
  const [events, setEvents] = useState<Event[] | undefined>(cache.get(key));
  useEffect(() => {
    let active = true, timer = 0, offset = 0;
    let all: Event[] = running ? [] : cache.get(key) ?? [];
    if (!running && cache.has(key)) return;
    async function load() {
      try {
        const r = await fetch("/api/workspace/" + encodeURIComponent(sid) + "/events/" + encodeURIComponent(run) + "?after=" + offset, { cache: "no-store" });
        if (r.ok) {
          const data = await r.json();
          all = all.concat(data.events ?? []);
          offset = data.offset ?? offset;
          if (!active) return;
          setEvents(all);
          if (!running) cache.set(key, all);
        }
      } catch {}
      if (active && running) timer = window.setTimeout(load, 1500);
    }
    load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [key, running]);
  const items = timeline(events ?? []);
  const last = events?.at(-1)?.type;
  const thinking = running && last === "model_start";
  if (!items.length && !thinking) return null;
  return (
    <div className="run-log">
      {items.map((item, i) =>
        item.kind === "thought" ? (
          <div className="run-item run-thought" key={i} title={item.text}>
            {brain}
            <span>{item.text}</span>
          </div>
        ) : (
          <Tools key={i} calls={item.calls} />
        ),
      )}
      {thinking && (
        <div className="run-item run-thinking">
          {brain}
          <span>Thinking</span>
        </div>
      )}
    </div>
  );
}
