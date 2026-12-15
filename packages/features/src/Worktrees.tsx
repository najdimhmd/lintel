import { useState } from "react";
import { Harness } from "@overbuilt/sdk";

type Checkout = {
  name: string; path: string; branch?: string; last: number; bytes: number;
  managed: boolean; pinned: boolean; checkpoint?: string; abandoned: boolean;
  eligible: boolean; reason: string;
  needed_by: string[];
};
type Inventory = {
  rows: Checkout[]; preview: string; merged: boolean | null; moved: boolean;
  reclaimable: number;
};
const size = (n: number) => n >= 1048576 ? `${(n / 1048576).toFixed(1)} MiB` : `${Math.ceil(n / 1024)} KiB`;

export function Worktrees({ delivery }: { delivery: string }) {
  const [days,setDays] = useState("30");
  const [data,setData] = useState<Inventory>();
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  const [dest,setDest] = useState("");
  const [moving,setMoving] = useState("");
  const [confirm,setConfirm] = useState(false);
  const [abandoned,setAbandoned] = useState(false);
  async function run(action="preview", row?: Checkout) {
    if (busy) return;
    setBusy(true);
    setMessage("");
    setConfirm(false);
    try {
      const api=new Harness();
      const {token}=await api.request<{token:string}>("/api/workspace");
      const result=await api.request<Inventory>("/api/workspace/worktrees",{
        delivery, action, days:days===""?null:Number(days), name:row?.name,
        pinned:!row?.pinned, destination:dest, preview:data?.preview,
      },token);
      setData(result);
      setMoving("");
      setDest("");
      if(action==="cleanup")setMessage("Clean checkouts removed. Branches and run history retained.");
      if(action==="repair")setMessage("Repository links repaired.");
      if(action==="move")setMessage("Checkout relocated.");
    } catch(error) {
      setMessage(error instanceof Error ? error.message : "Cannot inspect worktrees.");
    } finally { setBusy(false); }
  }
  const count=data?.rows.filter(r=>r.eligible).length??0;
  return <details className="worktree-care">
    <summary>Manage worktrees</summary>
    <fieldset disabled={busy}>
      <div className="delivery-tools">
        <label>Retain for days <input type="number" min="0" max="3650" value={days}
          onChange={e=>{setDays(e.target.value);setData(undefined);setConfirm(false);}} /></label>
        <button className="tool" onClick={()=>run()}>{busy?"Checking…":"Preview retention"}</button>
      </div>
      <p role="status">{message}</p>
      {data && <>
        <strong>{size(data.reclaimable)} reclaimable · {count} eligible</strong>
        {data.moved ? <div className="delivery-tools">
          <input aria-label="Moved repository path" placeholder="New repository path" value={dest}
            onChange={e=>setDest(e.target.value)} />
          <button className="tool" onClick={()=>run("repair")}>Repair links</button>
        </div> : data.merged===false ? <button className="tool" onClick={()=>run("verify")}>
          Check PR merge
        </button> : data.merged && <p>PR merge confirmed for this checkpoint.</p>}
        <label><input type="checkbox" checked={abandoned} onChange={e=>setAbandoned(e.target.checked)} />
          Abandoned only ({data.rows.filter(r=>r.abandoned).length})</label>
        {abandoned && <p>Inactive task checkouts can still be protected. Only those marked Eligible can be removed.</p>}
        {data.rows.filter(r=>!abandoned||r.abandoned).map(r=><article key={r.name}>
          <div className="delivery-tools"><b>{r.name}</b><span>{size(r.bytes)}</span>
            <span>Last activity · {new Date(r.last*1000).toLocaleString()}</span></div>
          <p title={r.path}>{r.path.length>64?"…/"+r.path.split("/").slice(-3).join("/"):r.path}</p>
          <strong>{r.reason}</strong>
          {r.checkpoint && <p>Checkpoint {r.checkpoint.slice(0,12)} · {r.branch || "Detached or unavailable"} · Git refs retained</p>}
          {!!r.needed_by?.length && <p>Referenced by {r.needed_by.join(", ")}</p>}
          {r.managed && <div className="delivery-tools">
            <button className="tool" onClick={()=>run("pin",r)}>{r.pinned?"Unpin":"Pin for investigation"}</button>
            {moving===r.name ? <>
              <input aria-label="Destination path" placeholder="New absolute path" value={dest} onChange={e=>setDest(e.target.value)} />
              <button className="tool" onClick={()=>run("move",r)}>Move checkout</button>
              <button className="tool" onClick={()=>setMoving("")}>Cancel</button>
            </> : <button className="tool" onClick={()=>{setMoving(r.name);setDest("");}}>Relocate</button>}
          </div>}
        </article>)}
        {count>0 && !data.moved && <div className="delivery-tools">
          {confirm ? <>
            <p>Remove {count} eligible checkouts? Branches and history stay available.</p>
            <button className="tool" onClick={()=>run("cleanup")}>Confirm removal</button>
            <button className="tool" onClick={()=>setConfirm(false)}>Cancel</button>
          </> : <button className="tool" onClick={()=>setConfirm(true)}>Clean up eligible worktrees</button>}
        </div>}
      </>}
    </fieldset>
  </details>;
}
