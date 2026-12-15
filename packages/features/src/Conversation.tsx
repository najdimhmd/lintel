import { createElement, Fragment, useState, useLayoutEffect, useRef, type ReactNode } from "react";
import { RunLog } from "./RunLog";
import { DependencyGraph } from "./DependencyGraph";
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
  act?: (id: string, action: string, value?: unknown) => void;
  failed?: boolean;
}>({ sessions: [], projects: [], choose: () => {} });
const labels: Record<string, string> = {
  question: "Answer needed",
  yours: "Review needed",
  running: "Running",
  failed: "Failed",
  stopped: "Stopped",
  waiting: "Waiting",
  passed: "Passed",
};
export function Projects({ workspace }: { workspace: string }) {
  const { projects: all, projectId, failed } = recent.useValue();
  const projects = workspace
    ? all.filter((p) => p.workspace === workspace)
    : all;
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
    else if (kind === "mermaid")
      parent.push(<DependencyGraph key={i} source={value} deliveryId={chat.current()?.deliveryId}/>);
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
const icon = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
);
const copyIcon = icon("M9 9h10v10H9zM5 15V5h10");
const reuseIcon = icon("M4 12a8 8 0 1 0 2.3-5.6M4 4v4h4");
const quoteIcon = icon("M7 7h4v4c0 3-2 5-4 5M14 7h4v4c0 3-2 5-4 5");
export const chat = live<{
  deliveryId?: string;
  control?: Session["control"];
  token: string;
  refresh: () => Promise<void>;
  workspace: string;
  messages: Message[];
  markdown: boolean;
  sid: string;
  copy: (text: string) => void;
  preview: (run: string, action: "start" | "stop" | "show") => Promise<void>;
  retryFinal: (run: string) => Promise<void>;
  feedback: (run: string, prompt: string) => Promise<void>;
} | null>(null);
function RetryFinal({run}: {run: string}) {
  const current = chat.useValue()!;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return <section className="delivery">
    <p>Start Docker to retry the checks on this commit. The builder will stay off.</p>
    <Button disabled={busy} onClick={async () => {
      setBusy(true);
      setError("");
      try { await current.retryFinal(run); }
      catch (e) { setError(String(e)); }
      finally { setBusy(false); }
    }}>{busy ? "Checking Docker…" : "Retry final checks"}</Button>
    {error && <p role="alert">{error}</p>}
  </section>;
}
function Delivery({message}: {message: Message}) {
  const current = chat.useValue()!;
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const info = message.delivery!;
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const app = info.preview;
  const live = app?.state === "ready";
  const pending = app && ["starting", "reconnecting", "stopping"].includes(app.state);
  async function preview(action: "start" | "stop" | "show") {
    setPreviewBusy(true);
    setPreviewError("");
    try { await current.preview(message.run!, action); }
    catch (e) { setPreviewError(String(e)); }
    finally { setPreviewBusy(false); }
  }
  return <section className="delivery">
    {app && <>
      <div className="preview-actions">
        <Button className="primary" disabled={busy || previewBusy || !!pending}
          onClick={() => preview(live ? "show" : "start")}>
          {live ? "Show preview" : pending ? "Connecting…" : "Preview in Docker"}
        </Button>
        {(live || pending) && <Button disabled={busy || previewBusy || app.state === "stopping"}
          onClick={() => preview("stop")}>Stop preview</Button>}
        {live && <a href={app.url} target="_blank" rel="noopener noreferrer">Open tab ↗</a>}
      </div>
      {previewError && <p role="alert">{previewError}</p>}
      <div className="preview-info" data-status={app.state} role="status">
        {live ? app.url : app.state === "starting" ? "Waiting for the app to respond…"
          : app.state === "reconnecting" ? "Reconnecting to the app…"
          : app.state === "stopping" ? "Stopping preview…" : app.message || info.preview_command}
      </div>
    </>}
    <details open={!app}>
      <summary>{app ? "Run in Terminal" : info.title}</summary>
      <pre>{info.command}</pre>
      <Button onClick={() => current.copy(info.command)}>Copy command</Button>
    </details>
    <form onSubmit={async event => {
      event.preventDefault();
      if (busy || !text.trim()) return;
      setBusy(true);
      setError("");
      try { await current.feedback(message.run!, text); }
      catch (e) { setError(String(e)); }
      finally { setBusy(false); }
    }}>
      <label>What would you like to change?
        <textarea rows={2} maxLength={4000} required value={text}
          onChange={e=>setText(e.target.value)} placeholder="Describe the next change…" />
      </label>
      <small>Reopens this build and reruns its checks · {info.runtime && info.runtime + " · "}{info.budget}</small>
      <button type="submit" className="primary" disabled={!text.trim() || busy}>
        {busy ? "Reopening…" : "Request changes"}
      </button>
      {error && <p role="alert">{error}</p>}
    </form>
  </section>
}
export function Messages({ children }: { children: ReactNode }) {
  const current = chat.useValue();
  if (!current) return children;
  return <Timeline key={current.sid} current={current}>{children}</Timeline>;
}
function Timeline({current}:{current:NonNullable<ReturnType<typeof chat.current>>;children:ReactNode}){
  const { messages, markdown, sid, copy } = current;
  const [query,setQuery]=useState("");
  const [filter,setFilter]=useState("");
  const [tools,setTools]=useState(false);
  const [count,setCount]=useState(40);
  const [jump,setJump]=useState("");
  const anchor=useRef<{node:Element;top:number}|null>(null);
  const turn=new URLSearchParams(location.search).get("turn");
  const [end,setEnd]=useState<number|null>(null);
  const full=!!(filter||query||jump||turn);
  const limit=full?messages.length:end??messages.length;
  const start=full?0:Math.max(0,limit-count);
  useLayoutEffect(()=>{
    const live=()=>{setEnd(null);setCount(40);setFilter("");setQuery("");};
    window.addEventListener("timeline-live",live);
    return ()=>window.removeEventListener("timeline-live",live);
  },[]);
  useLayoutEffect(()=>{
    if(!anchor.current)return;
    const {node,top}=anchor.current;
    document.getElementById("messages")!.scrollTop+=node.getBoundingClientRect().top-top;
    anchor.current=null;
  },[count,limit]);
  useLayoutEffect(()=>{
    if(!jump)return;
    const list=document.getElementById("messages")!;
    const find=()=>{
      const group=list.querySelector<HTMLElement>(`.run-tools[data-${jump}]:not([data-${jump}="0"])`);
      if(!group)return false;
      const button=group.querySelector<HTMLButtonElement>(".run-row")!;
      if(group.dataset.open==="false")button.click();
      else if(jump==="unread")group.dispatchEvent(new Event("mark-read"));
      button.focus({preventScroll:true});button.scrollIntoView({block:"center"});
      requestAnimationFrame(()=>{
        const result=group.querySelector<HTMLDetailsElement>(jump==="saved"?'li[data-bookmark=true] details':'li[data-first=true] details');
        if(result){result.open=true;result.scrollIntoView({block:"center"});}
      });
      setJump("");return true;
    };
    if(find())return;
    const observer=new MutationObserver(()=>{if(find())observer.disconnect();});
    observer.observe(list,{subtree:true,childList:true,attributes:true,attributeFilter:["data-unread","data-saved"]});
    const timer=setTimeout(()=>{observer.disconnect();setJump("");},3500);
    return ()=>{observer.disconnect();clearTimeout(timer);};
  },[jump]);
  if (!messages.length)
    return (
      <div className="welcome">
        <h2>
          What should we build in{" "}
          {current.workspace.split("/").filter(Boolean).pop() ||
            current.workspace}
          ?
        </h2>
      </div>
    );
  const retries=new Map<string,Message[]>();
  const parents=new Map<string,string>();
  for(const m of messages)if(m.id&&m.retried_as)parents.set(m.retried_as,m.id);
  let lastReply:Message|undefined;
  let turnNumber=0;
  for(const m of messages){
    const parent=m.continuation||(m.id&&parents.get(m.id));
    if(!parent)continue;
    const root=parents.get(parent)||parent;
    if(m.id)parents.set(m.id,root);
    retries.set(root,[...(retries.get(root)||[]),m]);
  }
  return <>
    {messages.length>1&&<details className="timeline-tools" open={tools} onToggle={e=>setTools(e.currentTarget.open)}>
      <summary>Timeline{filter?" · "+filter:""}</summary>
      <input aria-label="Search turns" placeholder="Search turns" value={query} onChange={e=>setQuery(e.target.value)}/>
      <button aria-pressed={!!filter} onClick={()=>setFilter(filter?"":"Decisions and blockers")}>{filter?"All turns":"Decisions and blockers"}</button>
      {["unread","saved"].map(mode=><button key={mode} onClick={()=>{setEnd(null);setCount(messages.length);setFilter("");setQuery("");setJump(mode);}}>{mode==="unread"?"First unread result":"Saved results"}</button>)}
    </details>}
    {start>0&&<button onClick={()=>{
      const node=document.querySelector("#messages article")!;
      anchor.current={node,top:node.getBoundingClientRect().top};
      setEnd(Math.min(limit,start+40));
      setCount(80);
    }}>Load earlier turns ({start})</button>}
    {messages.map((m, i) => {
    const previous=lastReply;
    if(m.role==="assistant")lastReply=m;
    if(m.role==="user")turnNumber++;
    if(i<start||i>=limit||(query&&!m.text?.toLowerCase().includes(query.toLowerCase())))return null;
    const elapsed=m.role==="assistant"&&m.time&&previous?.time?Math.max(0,Math.round(m.time-previous.time)):null;
    const blocked=["failed","stopped","interrupted","paused","over budget"].includes(m.status)||m.delivery||m.retry_final||/\b(approved|denied|blocked|decision|checkpoint)\b/i.test(m.text);
    if(filter&&!blocked)return m.role==="user"&&m.id&&m.result?<div className="blocked-only" key={m.id}><RunLog sid={sid} run={m.id} running={false}/></div>:null;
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
    const when = m.time
      ? new Date(m.time * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
      : "";
    const running = ["running", "queued", "stopping"].includes(m.status);
    const actions = (
      <div className="message-meta">
        <strong>{mine ? "You" : "Assistant"}</strong>
        {m.status !== "completed" && <span className="message-status">{m.status}</span>}
        {when && <time>{when}</time>}
        {elapsed!==null&&<time>{elapsed}s since reply</time>}
        <Button className="icon-action" title="Copy" aria-label="Copy" onClick={() => copy(m.text)}>
          {copyIcon}
        </Button>
        {location.pathname !== "/logs" && m.text && (
          <Button
            className="reuse-text icon-action"
            title={mine ? "Reuse prompt" : "Quote reply"}
            aria-label={mine ? "Reuse prompt" : "Quote reply"}
            onClick={reuse}
          >
            {mine ? reuseIcon : quoteIcon}
          </Button>
        )}
      </div>
    );
    const body = (
      <>
        <Prose message={m} markdown={markdown} />
        {m.retry_final === true && m.run && i === messages.length - 1 && location.pathname !== "/logs" &&
          <RetryFinal key={m.run} run={m.run} />}
        {m.delivery && m.run && i === messages.length - 1 && location.pathname !== "/logs" &&
          <Delivery key={m.run} message={m} />}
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
            <a key={file.file} className="file" href={url} target="_blank" rel="noopener">
              {file.type.startsWith("image/") && <img src={url} alt={file.name} />}
              {file.name}
            </a>
          );
        })}
      </>
    );
    return (
      <Fragment key={m.id ?? i}>
        {query&&<strong className="turn-boundary">Turn {turnNumber} · {m.role}</strong>}
        {m.id&&retries.has(m.id)&&<details className="turn-retries"><summary>Retries ({retries.get(m.id)!.length})</summary>{retries.get(m.id)!.map(child=><a key={child.id} href={`?session=${sid}&turn=${child.id}`}>{child.status} · {child.text.slice(0,70)}</a>)}</details>}
        <article className={"message " + m.role} data-status={m.status} id={m.id ? `turn-${m.id}` : undefined}>
          {mine ? (
            <div className="bubble-row">
              {actions}
              <div className="bubble">{body}</div>
            </div>
          ) : (
            <>
              {body}
              {actions}
            </>
          )}
        </article>
        {mine && m.id && (m.result || running) && (
          <RunLog sid={sid} run={m.id} running={running} />
        )}
      </Fragment>
    );
  })}
  {limit<messages.length&&<button data-newer={messages.length-limit} onClick={()=>{
    const node=document.querySelector("#messages article:last-of-type")!;
    anchor.current={node,top:node.getBoundingClientRect().top};
    const next=Math.min(messages.length,limit+40);
    setEnd(next===messages.length?null:next);
  }}>Load newer turns ({messages.length-limit})</button>}
  </>;
}
