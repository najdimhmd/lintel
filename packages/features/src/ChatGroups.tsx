import { useEffect, useState } from "react";
import { Harness, type Session } from "@overbuilt/sdk";
import { recent } from "./Conversation";

type Group = {
  name: string;
  collapsed?: boolean;
  section?: "Pinned" | "Groups" | "Archive";
};
type Library = {
  groups: Record<string, Group>;
  membership: Record<string, string>;
};
const key = "lintel.chatGroups.v1";
const api = new Harness();
const busy = (s: Session) =>
  ["running", "queued", "stopping", "detached", "Approval needed"].includes(
    s.status,
  );
function load(): Library {
  try {
    const data = JSON.parse(localStorage.getItem(key) || "null");
    if (data?.groups && data?.membership) return data;
  } catch {
    /* Storage may be unavailable. */
  }
  return { groups: {}, membership: {} };
}
export function archived(session:Session) {
  const saved=load();
  const id=saved.membership[session.id]??session.delivery_id;
  return id && saved.groups[id]?.section==="Archive" && !busy(session);
}
export function useChatGroups() {
  const [library, setLibrary] = useState(load);
  const [error, setError] = useState("");
  function store(next: Library) {
    try {
      localStorage.setItem(key, JSON.stringify(next));
      setLibrary(next);
      setError("");
    } catch {
      setError("Could not save conversation groups.");
    }
  }
  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === key) setLibrary(load());
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);
  const groupOf = (s: Session) =>
    library.membership[s.id] ?? s.delivery_id ?? "";
  return { library, store, error, setError, groupOf };
}

export function ChatGroups({
  model,
  root,
  options,
}: {
  model: ReturnType<typeof useChatGroups>;
  root: string;
  options: (s: Session, x: number, y: number) => void;
}) {
  const { sessions, choose, sid } = recent.useValue();
  const { library, store, error, setError, groupOf } = model;
  const [selected, setSelected] = useState<string[]>([]);
  const [name, setName] = useState("");
  const [editing, edit] = useState("");
  const [query, search] = useState("");
  const [hits, setHits] = useState<Record<string, string[]>>({});
  useEffect(() => {
    if (!query.trim()) return;
    let active = true;
    const timer = setTimeout(() => {
      api
        .request<Record<string, string[]>>(
          "/api/workspace/search?q=" + encodeURIComponent(query),
        )
        .then((value) => {
          if (active) setHits(value);
        })
        .catch(() => {
          if (active) setError("Conversation search unavailable.");
        });
    }, 180);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [query]);
  const buckets = new Map<string, Session[]>();
  for (const s of sessions) {
    const id = groupOf(s);
    if (!id) continue;
    if (!buckets.has(id)) buckets.set(id, []);
    buckets.get(id)!.push(s);
  }
  const entries = [...buckets].map(([id, rows]) => {
    const group = library.groups[id] ?? { name: id };
    const section =
      group.section === "Archive" && rows.some(busy)
        ? "Groups"
        : (group.section ?? "Groups");
    const visible = rows.filter(
      (s) =>
        !s.snoozed_until &&
        (!root || root === s.workspace) &&
        query
          .trim()
          .split(/\s+/)
          .every(
            (word) =>
              group.name.toLowerCase().includes(word.toLowerCase()) ||
              hits[s.id]?.includes(word),
          ),
    );
    return { id, group, rows, visible, section };
  });
  function change(id: string, group: Group) {
    store({ ...library, groups: { ...library.groups, [id]: group } });
  }
  async function archive(id: string, group: Group, rows: Session[]) {
    try {
      const latest = await api.request<{ sessions: Session[] }>(
        "/api/workspace",
      );
      if (
        latest.sessions.some((s) => rows.some((r) => r.id === s.id) && busy(s))
      ) {
        setError("Stop active runs and resolve approvals before archiving.");
        return;
      }
      change(id, { ...group, section: "Archive", collapsed:true });
    } catch {
      setError("Unable to check active runs.");
    }
  }
  return (
    <div className="chat-groups">
      <details>
        <summary>Organize chats</summary>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim() || !selected.length) return;
            const id = crypto.randomUUID();
            const membership = { ...library.membership };
            for (const chat of selected) membership[chat] = id;
            store({
              membership,
              groups: { ...library.groups, [id]: { name: name.trim() } },
            });
            setName("");
            setSelected([]);
            e.currentTarget.closest("details")!.open = false;
          }}
        >
          <input
            aria-label="Group name"
            placeholder="Group name"
            value={name}
            maxLength={64}
            onChange={(e) => setName(e.target.value)}
          />
          <div className="group-selection">
            {sessions.map((s) => (
              <label key={s.id}>
                <input
                  type="checkbox"
                  checked={selected.includes(s.id)}
                  onChange={(e) =>
                    setSelected(
                      e.target.checked
                        ? [...selected, s.id]
                        : selected.filter((id) => id !== s.id),
                    )
                  }
                />
                {s.title}
              </label>
            ))}
          </div>
          <button disabled={!name.trim() || !selected.length}>
            Create group ({selected.length})
          </button>
        </form>
      </details>
      {error && <p role="alert">{error}</p>}
      {entries.length > 0 && (
        <input
          aria-label="Search grouped messages"
          type="search"
          maxLength={300}
          placeholder="Group or message"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
      )}
      {["Pinned", "Groups", "Archive"].map((label) => {
        const items = entries.filter(
          (e) => e.section === label && e.visible.length,
        );
        if (!items.length) return null;
        return (
          <section key={label} aria-label={label}>
            <small>{label}</small>
            {items.map(({ id, group, rows, visible }) => {
              const pending = rows.filter(
                (s) => s.status === "Approval needed",
              ).length;
              const expanded = !group.collapsed;
              return (
                <div className="chat-group" key={id}>
                  {editing === id ? (
                    <input
                      autoFocus
                      onFocus={e=>e.currentTarget.select()}
                      aria-label="Rename group"
                      maxLength={64}
                      defaultValue={group.name}
                      onBlur={() => edit("")}
                      onKeyDown={(e) => {
                        if (e.key === "Escape") edit("");
                        if (e.key === "Enter" && e.currentTarget.value.trim()) {
                          change(id, {
                            ...group,
                            name: e.currentTarget.value.trim(),
                          });
                          edit("");
                        }
                      }}
                    />
                  ) : (
                    <button
                      aria-expanded={expanded}
                      onClick={() =>
                        change(id, { ...group, collapsed: expanded })
                      }
                    >
                      {expanded ? "▾" : "▸"} {group.name} · $
                      {rows.reduce((n, s) => n + (s.spend || 0), 0).toFixed(2)}
                      {rows.some((s) => s.unpriced) ? "+" : ""}
                      {pending > 0 && (
                        <strong>{pending} awaiting approval</strong>
                      )}
                    </button>
                  )}
                  {rows.filter(s=>s.status==="Approval needed").map(s=>(
                    <button key={s.id} title={s.workspace} onClick={()=>choose(s.id)}>
                      Review worker · {s.title}
                    </button>
                  ))}
                  {expanded && (
                    <>
                      <div className="group-tools">
                        <button onClick={() => edit(id)}>Rename</button>
                        {label !== "Archive" && (
                          <button
                            onClick={() =>
                              change(id, {
                                ...group,
                                section:
                                  label === "Pinned" ? "Groups" : "Pinned",
                              })
                            }
                          >
                            {label === "Pinned" ? "Unpin" : "Pin group"}
                          </button>
                        )}
                        <button
                          onClick={() =>
                            label === "Archive"
                              ? change(id, { ...group, section: "Groups" })
                              : void archive(id, group, rows)
                          }
                        >
                          {label === "Archive" ? "Restore" : "Archive"}
                        </button>
                      </div>
                      {visible.map((s) => (
                        <div key={s.id} className="group-row">
                          <button
                            aria-current={s.id === sid}
                            onClick={() => choose(s.id)}
                          >
                            {s.title}
                          </button>
                          <button
                            aria-label={"Options for " + s.title}
                            onClick={(e) => {
                              const r = e.currentTarget.getBoundingClientRect();
                              options(s, r.left, r.bottom);
                            }}
                          >
                            •••
                          </button>
                          <button
                            aria-label={"Detach " + s.title}
                            title="Detach from group"
                            onClick={() =>
                              store({
                                ...library,
                                membership: {
                                  ...library.membership,
                                  [s.id]: "",
                                },
                              })
                            }
                          >
                            ↗
                          </button>
                        </div>
                      ))}
                    </>
                  )}
                </div>
              );
            })}
          </section>
        );
      })}
    </div>
  );
}
