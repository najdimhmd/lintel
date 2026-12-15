import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Session } from "@overbuilt/sdk";

type Info = {
  pending: boolean;
  question: string;
  verified?: number;
  changed: number | null;
  provider?: string;
  model?: string;
};
type Target = { id: string; anchor: HTMLElement };
export function ThreadPreview({ sessions }: { sessions: Session[] }) {
  const [target, setTarget] = useState<Target | null>(null);
  const [info, setInfo] = useState<Info | null>(null);
  const card = useRef<HTMLDivElement>(null);
  const row = sessions.find((s) => s.id === target?.id);
  useEffect(() => {
    let timer: number | undefined;
    let held: HTMLElement | null = null;
    const hide = () => {
      clearTimeout(timer);
      held = null;
      setTarget(null);
    };
    const trigger = (e: Event) =>
      e.target instanceof Element
        ? e.target.closest<HTMLElement>("[data-thread]")
        : null;
    const start = (e: Event) => {
      const anchor = trigger(e);
      if (
        !anchor ||
        anchor.contains((e as MouseEvent).relatedTarget as Node | null)
      )
        return;
      const touch = e instanceof PointerEvent && e.pointerType === "touch";
      if (touch && e.type === "pointerover") return;
      if (!touch && e.type === "pointerdown") {
        hide();
        return;
      }
      if (e.type === "focusin" && !anchor.matches(":focus-visible")) return;
      hide();
      timer = window.setTimeout(
        () => {
          if (!anchor.isConnected) return;
          if (touch) held = anchor;
          setInfo(null);
          setTarget({ id: anchor.dataset.thread!, anchor });
        },
        touch ? 550 : e.type === "focusin" ? 120 : 360,
      );
    };
    const leave = (e: Event) => {
      const anchor = trigger(e);
      if (
        anchor &&
        !held &&
        !anchor.contains((e as MouseEvent).relatedTarget as Node | null)
      )
        hide();
    };
    const release = () => {
      if (!held) clearTimeout(timer);
    };
    const click = (e: MouseEvent) => {
      if (held && trigger(e) === held) {
        e.preventDefault();
        e.stopPropagation();
        held = null;
        return;
      }
      hide();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") hide();
    };
    const abort = new AbortController();
    const options = { signal: abort.signal };
    for (const type of ["pointerover", "pointerdown", "focusin"])
      document.addEventListener(type, start, options);
    for (const type of ["pointerout", "focusout"])
      document.addEventListener(type, leave, options);
    document.addEventListener("pointerup", release, options);
    document.addEventListener("pointercancel", hide, options);
    document.addEventListener("click", click, { ...options, capture: true });
    document.addEventListener("keydown", key, options);
    window.addEventListener("scroll", hide, { ...options, capture: true });
    for (const type of ["resize", "blur", "lintel-privacy"])
      window.addEventListener(type, hide, options);
    window.addEventListener(
      "storage",
      (event) => {
        if (event.key === "lintel.review.preview-privacy") hide();
      },
      options,
    );
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, []);
  useEffect(() => {
    if (!row || !target?.anchor.isConnected) {
      setTarget(null);
      return;
    }
    const abort = new AbortController();
    let masked = true;
    try {
      masked = localStorage.getItem("lintel.review.preview-privacy") === "yes";
    } catch {
      /* Stay masked. */
    }
    fetch(`/api/workspace/${row.id}/thread-preview?masked=${masked ? 1 : 0}`, {
      signal: abort.signal,
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!abort.signal.aborted) {
          if (data) setInfo(data);
          else setTarget(null);
        }
      })
      .catch(() => {
        if (!abort.signal.aborted) setTarget(null);
      });
    return () => abort.abort();
  }, [target, row?.id, row?.status, row?.updated]);
  useLayoutEffect(() => {
    if (!target || !card.current) return;
    const rect = target.anchor.getBoundingClientRect();
    const box = card.current;
    const left =
      rect.right + 10 + box.offsetWidth <= innerWidth
        ? rect.right + 10
        : rect.left;
    const top =
      rect.bottom + box.offsetHeight + 10 < innerHeight
        ? rect.bottom + 6
        : rect.top - box.offsetHeight - 6;
    box.style.left =
      Math.max(8, Math.min(left, innerWidth - box.offsetWidth - 8)) + "px";
    box.style.top =
      Math.max(8, Math.min(top, innerHeight - box.offsetHeight - 8)) + "px";
    target.anchor.setAttribute("aria-describedby", "thread-preview");
    return () => target.anchor.removeAttribute("aria-describedby");
  }, [target, info, row?.title]);
  if (!row || !target || !info) return null;
  return createPortal(
    <div id="thread-preview" role="tooltip" ref={card}>
      <strong>{row.title}</strong>
      {info.pending && (
        <p>{info.question || "Approval requested · snippet hidden"}</p>
      )}
      <span>
        {[info.provider, info.model].filter(Boolean).join(" · ") ||
          "No model recorded"}
      </span>
      <span>
        {info.changed === null
          ? "No Git status"
          : `${info.changed} changed file${info.changed === 1 ? "" : "s"}`}
      </span>
      <span>
        {info.verified
          ? `Verified ${new Date(info.verified * 1000).toLocaleString()}`
          : "No verified run yet"}
      </span>
    </div>,
    document.body,
  );
}
