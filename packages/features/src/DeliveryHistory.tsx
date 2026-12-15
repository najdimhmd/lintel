import { useEffect, useState } from "react";
import { Harness } from "@overbuilt/sdk";
import { Recovery } from "./Recovery";
import { Worktrees } from "./Worktrees";

type Delivery = {
  id: string;
  root: string;
  status: string;
  updated: string;
  waves: number;
  verified_waves: number;
  cost_usd: number;
  partial: boolean;
  worker_seconds: number;
  model_seconds: number;
  setup?: {task:string; stage:string; status:string; seconds:number; time:number}[];
  tasks: { id: string; wave: number; status: string; commit?: string; waiting_for: string[] }[];
  error?: string;
  publication?: { url: string; number: number };
};

export function DeliveryHistory() {
  const [runs, setRuns] = useState<Delivery[]>([]);
  const [filter, setFilter] = useState("");
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    const api = new Harness();
    let active = true;
    let timer: number;
    async function load() {
      try {
        const data = await api.request<{ deliveries: Delivery[] }>("/api/workspace/deliveries");
        if (active) {
          setRuns(data.deliveries);
          setOffline(false);
        }
      } catch {
        if (active) setOffline(true);
      }
      if (active) timer = window.setTimeout(load, 3000);
    }
    void load();
    return () => { active = false; clearTimeout(timer); };
  }, []);
  const visible = runs.filter(run => !filter || run.status === filter);
  return (
    <section className="delivery-history" aria-label="Delivery history">
      <div className="delivery-tools">
        <strong>Deliveries</strong>
        <span role="status">{offline ? "Reconnecting…" : `${runs.filter(r => r.status === "running").length} running`}</span>
        {runs.length > 0 && (
          <select value={filter} aria-label="Delivery status" onChange={e => setFilter(e.target.value)}>
            <option value="">All statuses</option>
            <option value="running">Running</option>
            <option value="paused">Paused</option>
            <option value="stopped">Stopped</option>
            <option value="verified">Verified</option>
            <option value="restored">Restored</option>
          </select>
        )}
        <a className="tool" href="/workspace?command=ship">New delivery</a>
      </div>
      {!visible.length && !offline && (
        <p>{runs.length ? "No deliveries match this status." : "Start from a brief to track tasks, checks and spend here."}</p>
      )}
      {visible.map(run => (
        <details key={run.id}>
          <summary>
            <b>{run.root.split("/").pop()}</b> · {run.id}
            <span>{run.status} · {run.verified_waves}/{run.waves} waves · ${run.cost_usd.toFixed(2)}{run.partial && "+"}</span>
          </summary>
          <p>{run.root} · {run.worker_seconds}s of work · {run.model_seconds}s in model calls · {new Date(run.updated).toLocaleString()}</p>
          {run.setup?.length ? <section className="setup-progress" aria-label="Worktree setup">
            <strong>Worktree setup · {Array.from(new Map(run.setup.map(s=>[s.task,s.seconds])).values())
              .reduce((total,s)=>total+s,0).toFixed(2)}s across tasks</strong>
            <p aria-live="polite">{run.setup.at(-1)?.task} · {run.setup.at(-1)?.stage}</p>
            <details>
              <summary>Setup stages ({run.setup.length}) · elapsed per task</summary>
              {run.setup.map((s,i)=><p key={`${s.task}-${i}`} data-stage={s.status}>
                {s.task} · {s.stage} · +{s.seconds}s
              </p>)}
            </details>
          </section> : null}
          {run.tasks.map(task => (
            <div className="delivery-task" key={task.id}>
              <span>Wave {task.wave}</span>
              <b>{task.id}</b>
              {task.waiting_for.length > 0 && <span>Needs {task.waiting_for.join(", ")}</span>}
              <code>{task.commit?.slice(0, 8)}</code>
              <span>{task.status}</span>
            </div>
          ))}
          {run.error && <p role="status">{run.error}</p>}
          {run.status !== "running" && <Recovery delivery={run.id} />}
          {run.status !== "running" && <Worktrees delivery={run.id} />}
          {run.publication && /^https:\/\/github\.com\//.test(run.publication.url) && (
            <a href={run.publication.url} target="_blank" rel="noreferrer">PR #{run.publication.number}</a>
          )}
          <a download={`${run.id}.json`} href={"data:application/json;charset=utf-8," + encodeURIComponent(JSON.stringify(run, null, 2))}>Download report</a>
        </details>
      ))}
    </section>
  );
}
