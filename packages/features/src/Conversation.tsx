import { createElement, type ReactNode } from "react";
import type { Project, Session, Message } from "@overbuilt/sdk";
import { Button } from "@overbuilt/ui";
import { projectName } from "./ui.js";
import { live } from "./live";

export const recent = live<{
  sessions: Session[];
  projects: Project[];
  sid?: string;
  projectId?: string;
  choose: (id: string) => void;
  failed?: boolean;
}>({ sessions: [], projects: [], choose: () => {} });
export function Sessions() {
  const { sessions, sid, choose } = recent.useValue();
  return sessions.length ? (
    sessions.map((s) => (
      <Button
        key={s.id}
        aria-current={s.id === sid}
        onClick={() => choose(s.id)}
      >
        {s.title}
        <small>
          {s.status} · {s.workspace.split("/").filter(Boolean).pop()}
        </small>
      </Button>
    ))
  ) : (
    <p className="empty-conversations">No conversations yet</p>
  );
}
const labels: Record<string, string> = {
  question: "Answer needed",
  yours: "Review needed",
  running: "Running",
  failed: "Failed",
  stopped: "Stopped",
  waiting: "Waiting",
  passed: "Passed",
};
export function Projects() {
  const { projects, projectId, failed } = recent.useValue();
  return projects.length ? (
    projects.map((p) => {
      const state = p.asking ? "question" : p.status;
      return (
        <a
          key={p.id}
          href={
            (location.pathname === "/logs" ? "/logs?project=" : "/p/") +
            encodeURIComponent(p.id)
          }
          aria-current={projectId === p.id ? "page" : undefined}
          data-running={p.status === "running"}
          data-state={state}
          title={"Build: " + p.name}
        >
          <span>{projectName(p)}</span>
          <small className="build-meta">
            <strong>{labels[state] ?? state}</strong>
            {!!p.milestones && (
              <span>
                {p.passed} / {p.milestones}
              </span>
            )}
          </small>
          {!!p.milestones && (
            <progress
              max={p.milestones}
              value={p.passed}
              aria-label={projectName(p) + " milestones passed"}
            />
          )}
        </a>
      );
    })
  ) : (
    <p className="empty-conversations">
      {failed ? "Build list unavailable" : "No project builds yet"}
    </p>
  );
}

const allowed = new Set(
  "p h1 h2 h3 h4 h5 h6 em strong s blockquote ul ol li table thead tbody tr th td".split(
    " ",
  ),
);
function Prose({ message, markdown }: { message: Message; markdown: boolean }) {
  const plain = <div className="message-text">{message.text}</div>;
  if (!markdown || !message.formatted) return plain;
  const stack: { tag: string; start?: number; children: ReactNode[] }[] = [
    { tag: "div", children: [] },
  ];
  for (const [i, [kind, value, start]] of message.formatted.entries()) {
    const parent = stack.at(-1)!.children;
    if (kind === "open" && allowed.has(value))
      stack.push({ tag: value, start, children: [] });
    else if (kind === "close" && stack.length > 1) {
      const node = stack.pop()!;
      stack
        .at(-1)!
        .children.push(
          createElement(
            node.tag,
            { key: i, start: node.tag === "ol" ? node.start : undefined },
            node.children,
          ),
        );
    } else if (kind === "text") parent.push(value);
    else if (kind === "code") parent.push(<code key={i}>{value}</code>);
    else if (kind === "block")
      parent.push(
        <pre key={i}>
          <code>{value}</code>
        </pre>,
      );
    else if (kind === "break") parent.push(<br key={i} />);
    else if (kind === "rule") parent.push(<hr key={i} />);
    else return plain;
  }
  return stack.length === 1 ? (
    <div className="message-text chat-prose">{stack[0].children}</div>
  ) : (
    plain
  );
}
export const chat = live<{
  messages: Message[];
  markdown: boolean;
  sid: string;
  copy: (text: string) => void;
} | null>(null);
export function Messages({ children }: { children: ReactNode }) {
  const current = chat.useValue();
  if (!current) return children;
  const { messages, markdown, sid, copy } = current;
  if (!messages.length)
    return (
      <div className="welcome">
        Describe what you want to build. Your agent will work in this folder.
      </div>
    );
  return messages.map((m, i) => {
    const mine = m.role === "user";
    function reuse() {
      const input = document.querySelector<HTMLTextAreaElement>("#prompt")!;
      input.value +=
        (input.value ? "\n\n" : "") +
        (mine ? m.text : m.text.replace(/^/gm, "> ") + "\n\n");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    }
    return (
      <article key={i} className={"message " + m.role}>
        <div className="message-meta">
          <strong>{mine ? "You" : "Assistant"}</strong>
          <span>{m.status}</span>
          {location.pathname !== "/logs" && m.text && (
            <Button className="reuse-text" onClick={reuse}>
              {mine ? "Reuse prompt" : "Quote reply"}
            </Button>
          )}
          <Button onClick={() => copy(m.text)}>Copy</Button>
        </div>
        <Prose message={m} markdown={markdown} />
        {m.project_id && (
          <a className="file" href={"/p/" + encodeURIComponent(m.project_id)}>
            Open milestone workshop ↗
          </a>
        )}
        {m.attachments?.map((file) => {
          const url =
            "/api/workspace/" +
            encodeURIComponent(sid) +
            "/attachments/" +
            encodeURIComponent(file.file);
          return (
            <a
              key={file.file}
              className="file"
              href={url}
              target="_blank"
              rel="noopener"
            >
              {file.type.startsWith("image/") && (
                <img src={url} alt={file.name} />
              )}
              {file.name}
            </a>
          );
        })}
      </article>
    );
  });
}
