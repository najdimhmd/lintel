import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { Session } from "@overbuilt/sdk";
import { actionLabel } from "./RunControl";
import { recent } from "./Conversation";
import { startConversationIn } from "./workspaces";

const glyph = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
);
const icons = {
  pin: glyph("M9 4h6l-1 6 4 4H6l4-4zM12 14v6"),
  rename: glyph("M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4"),
  chat: glyph("M5 5h14v10H9l-4 4zM12 8v4M10 10h4"),
  copy: glyph("M9 9h10v10H9zM5 15V5h10"),
  stop: glyph("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9 9h6v6H9z"),
  pause: glyph("M8 5v14M16 5v14"),
  resume: glyph("M8 5l11 7-11 7z"),
  trash: glyph("M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"),
};

export type MenuAt = { session: Session; x: number; y: number };

function morning(business: boolean) {
  const date = new Date();
  date.setHours(9, 0, 0, 0);
  do { date.setDate(date.getDate() + 1); }
  while (business && [0, 6].includes(date.getDay()));
  return date;
}

export function ThreadMenu({
  at,
  close,
  rename,
}: {
  at: MenuAt;
  close: () => void;
  rename: (id: string) => void;
}) {
  const { act } = recent.useValue();
  const box = useRef<HTMLDivElement>(null);
  const [confirmDelete, setConfirm] = useState(false);
  const [snooze, setSnooze] = useState(false);
  const [custom, setCustom] = useState("");
  const wake = (date: Date) => act?.(s.id, "snooze", Math.floor(date.getTime() / 1000));
  const [pos, setPos] = useState({ left: at.x, top: at.y });
  const s = at.session;
  const active = ["running", "queued", "pausing", "stopping", "Approval needed"].includes(s.status);

  useLayoutEffect(() => {
    const el = box.current!;
    const { offsetWidth: w, offsetHeight: h } = el;
    setPos({
      left: Math.max(8, Math.min(at.x, innerWidth - w - 8)),
      top: Math.max(8, Math.min(at.y, innerHeight - h - 8)),
    });
    el.querySelector<HTMLElement>("[role=menuitem]:not([aria-disabled=true])")?.focus();
  }, [at, snooze]);
  useEffect(() => {
    const away = (e: Event) => {
      if (!box.current?.contains(e.target as Node)) close();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    document.addEventListener("pointerdown", away, true);
    document.addEventListener("keydown", key);
    addEventListener("resize", close);
    addEventListener("blur", close);
    return () => {
      document.removeEventListener("pointerdown", away, true);
      document.removeEventListener("keydown", key);
      removeEventListener("resize", close);
      removeEventListener("blur", close);
    };
  }, [close]);

  const run = (fn: () => void) => () => {
    fn();
    close();
  };
  const item = (
    icon: ReactNode,
    label: string,
    onSelect: () => void,
    opts: { danger?: boolean; disabled?: boolean; keep?: boolean } = {},
  ) => (
    <button
      type="button"
      role="menuitem"
      className={"menu-item" + (opts.danger ? " danger" : "")}
      aria-disabled={opts.disabled || undefined}
      onClick={opts.disabled ? undefined : opts.keep ? onSelect : run(onSelect)}
    >
      {icon}
      <span>{label}</span>
    </button>
  );

  return (
    <div
      ref={box}
      id="thread-menu"
      className="thread-menu"
      role="menu"
      aria-label={"Actions for " + s.title}
      style={{ left: pos.left, top: pos.top }}
      onContextMenu={(e) => e.preventDefault()}
      onKeyDown={(e) => {
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        e.preventDefault();
        const items = [...box.current!.querySelectorAll<HTMLElement>("[role=menuitem]:not([aria-disabled=true])")];
        const i = items.indexOf(document.activeElement as HTMLElement);
        items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length]?.focus();
      }}
    >
      {snooze ? <>
        {item(icons.resume, "Tomorrow at 9 AM", () => wake(morning(false)))}
        {item(icons.resume, "Next business day at 9 AM", () => wake(morning(true)))}
        <label className="wake-time">Custom time
          <input type="datetime-local" value={custom} onChange={e => setCustom(e.target.value)} />
          <small>{Intl.DateTimeFormat().resolvedOptions().timeZone}</small>
        </label>
        {item(icons.pin, "Set reminder", () => wake(new Date(custom)), {
          disabled: !(new Date(custom).getTime() > Date.now()),
        })}
        {item(null, "Back", () => setSnooze(false), {keep:true})}
      </> : <>
      {s.snoozed_until ? <>
        <div className="wake-time"><strong>{s.title}</strong>Until {new Date(s.snoozed_until * 1000).toLocaleString()}</div>
        {item(icons.resume, "Unsnooze", () => act?.(s.id, "snooze", null))}
      </> : item(icons.resume, "Snooze…", () => setSnooze(true), {
        keep:true, disabled:["Approval needed", "failed", "over budget"].includes(s.status),
      })}
      {item(icons.pin, s.pinned ? "Unpin" : "Pin to top", () => act?.(s.id, "pin", !s.pinned))}
      {item(icons.rename, "Rename", () => rename(s.id))}
      <hr />
      {item(icons.chat, "New conversation in " + (s.workspace.split("/").filter(Boolean).pop() || "this folder"), () => startConversationIn(s.workspace))}
      {item(icons.copy, "Copy folder path", () => void navigator.clipboard?.writeText(s.workspace).catch(() => {}))}
      <hr />
      {s.control && s.control.action !== "pausing" &&
        item(icons[s.control.action], actionLabel(s.control), () => act?.(s.id, "control", s.control))}
      {active && item(icons.stop, "Stop run", () => act?.(s.id, "stop"), { danger: true })}
      {item(
        icons.trash,
        confirmDelete ? "Click again to delete" : "Delete conversation…",
        confirmDelete ? run(() => act?.(s.id, "delete")) : () => setConfirm(true),
        { danger: true, disabled: active || s.status === "detached", keep: true },
      )}
      </>}
    </div>
  );
}
