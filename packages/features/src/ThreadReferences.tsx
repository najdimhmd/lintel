import { useEffect, useRef, useState } from "react";
import { Harness, type Message } from "@overbuilt/sdk";
import { recent, chat } from "./Conversation";
import { archived } from "./ChatGroups";

const api = new Harness();
const marker = /\[\[thread:([a-f0-9]{32})#([a-f0-9]{32})\]\](?:\n> [^\n]*)*/g;
function show(id: string) {
  window.dispatchEvent(new CustomEvent("lintel-reference", { detail: id }));
}
export function InboundLinks() {
  const { sid, sessions } = recent.useValue();
  const sources = sessions.filter((s) => sid && s.references?.includes(sid));
  return sources.length ? (
    <div className="incoming-links">
      Referenced by{" "}
      {sources.map((s) => (
        <button key={s.id} onClick={() => show(s.id)}>
          {s.title}
        </button>
      ))}
    </div>
  ) : null;
}
export function ThreadReferences() {
  const { sid, sessions } = recent.useValue();
  const current = chat.useValue();
  const dialog = useRef<HTMLDialogElement>(null);
  const [source, setSource] = useState("");
  const [turn, setTurn] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [side, setSide] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const target = sessions.find((s) => s.id === source);
  const others = sessions.filter((s) => s.id !== sid);
  const selected = messages.find((m) => m.id === turn);
  const prompt = () => document.getElementById("prompt") as HTMLTextAreaElement;
  const refs = [...draft.matchAll(marker)];
  const dangling = refs.filter((m) => !sessions.some((s) => s.id === m[1]));
  const sent = [
    ...new Set(
      (current?.messages ?? [])
        .filter((m) => m.role === "user")
        .flatMap((m) =>
          [...(m.text ?? "").matchAll(marker)].map((match) => match[1]),
        ),
    ),
  ];
  useEffect(() => {
    const field = prompt();
    const sync = () => setDraft(field.value);
    const open = (event: Event) => {
      setSource((event as CustomEvent).detail);
      setSide(true);
    };
    sync();
    field.addEventListener("input", sync);
    window.addEventListener("lintel-reference", open);
    return () => {
      field.removeEventListener("input", sync);
      window.removeEventListener("lintel-reference", open);
    };
  }, [sid, current]);
  useEffect(() => {
    let active = true;
    setMessages([]);
    setTurn("");
    setError("");
    setCopied(false);
    if (source)
      api
        .request<{ messages: Message[] }>(
          "/api/workspace/" + encodeURIComponent(source),
        )
        .then((data) => {
          if (!active) return;
          const rows = data.messages.filter((m) => m.text && m.id);
          setMessages(rows);
          setTurn(rows.at(-1)?.id ?? "");
          if (!rows.length)
            setError("This conversation has no text to attach.");
        })
        .catch(() => {
          if (active) setError("The conversation is unavailable.");
        });
    return () => {
      active = false;
    };
  }, [source]);
  function replace(text: string, start: number, end: number) {
    const field = prompt();
    field.setRangeText(text, start, end, "end");
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.focus();
  }
  const insert = () => {
    if (!selected || !target) return;
    const field = prompt();
    const excerpt = `[[thread:${source}#${turn}]]\n> ${selected.text.replaceAll("\n", "\n> ")}\n`;
    const { selectionStart: start, selectionEnd: end } = field;
    if (field.value.length - end + start + excerpt.length > 100000) {
      setError("This turn exceeds the prompt limit.");
      return;
    }
    dialog.current?.close();
    replace(excerpt, start, end);
  };
  const preview = (
    <>
      <label>
        Conversation
        <select value={source} onChange={(e) => setSource(e.target.value)}>
          {others.map((s) => (
            <option key={s.id} value={s.id}>
              {s.title}
              {archived(s) ? " · Archived" : ""}
            </option>
          ))}
        </select>
      </label>
      {target && archived(target) && <span>Archived conversation</span>}
      {messages.length > 0 && (
        <label>
          Turn
          <select
            value={turn}
            onChange={(e) => {
              setTurn(e.target.value);
              setCopied(false);
            }}
          >
            {messages.map((m, i) => (
              <option key={m.id} value={m.id}>
                {i + 1} · {m.role} · {m.text.slice(0, 50)}
              </option>
            ))}
          </select>
        </label>
      )}
      {selected && (
        <>
          <pre>{selected.text}</pre>
          <small>
            About {Math.ceil(selected.text.length / 4)} tokens · 1 token per 4
            characters. Inserted text stays fixed.
          </small>
          <div className="runtime-actions">
            <button
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(
                    `/workspace?session=${source}`,
                  );
                  setCopied(true);
                } catch {
                  setError(`Copy this link: /workspace?session=${source}`);
                }
              }}
            >
              {copied ? "Copied" : "Copy thread link"}
            </button>
            {!side && (
              <button
                onClick={() => {
                  dialog.current?.close();
                  setSide(true);
                }}
              >
                Open beside
              </button>
            )}
            <button className="primary" onClick={insert}>
              Insert excerpt
            </button>
          </div>
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </>
  );
  return (
    <>
      <button
        id="link-thread"
        hidden
        onClick={() => {
          setSide(false);
          setSource(others[0]?.id ?? "");
          dialog.current?.showModal();
        }}
      />
      {(sent.length > 0 || refs.length > 0) && (
        <div className="reference-strip">
          {[...new Set([...sent, ...refs.map((m) => m[1])])].map((id) => {
            const s = sessions.find((item) => item.id === id);
            return s ? (
              <button key={id} onClick={() => show(id)}>
                {s.title}
                {archived(s) ? " · Archived" : ""}
              </button>
            ) : (
              <span key={id}>Missing thread</span>
            );
          })}
          {dangling.length > 0 && (
            <button
              onClick={() => {
                const field = prompt();
                const cleaned = field.value.replace(marker, (whole, id) =>
                  sessions.some((s) => s.id === id) ? whole : "",
                );
                replace(cleaned, 0, field.value.length);
              }}
            >
              Remove missing references
            </button>
          )}
        </div>
      )}
      <dialog
        className="thread-reference"
        ref={dialog}
        aria-label="Link a conversation"
        onClose={() => {
          if (!side) setSource("");
        }}
      >
        <button onClick={() => dialog.current?.close()}>Cancel</button>
        <h2>Link a conversation</h2>
        {!side &&
          (others.length ? (
            preview
          ) : (
            <p>Start another conversation to link it here.</p>
          ))}
      </dialog>
      {side && (
        <aside className="thread-reference" aria-label="Linked conversation">
          <button
            onClick={() => {
              setSide(false);
              setSource("");
            }}
          >
            Close reference
          </button>
          {preview}
        </aside>
      )}
    </>
  );
}
