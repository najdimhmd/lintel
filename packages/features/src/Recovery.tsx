import { useState } from "react";
import { Harness } from "@overbuilt/sdk";

type Entry = {
  before: string; target: string; operator: string; reason: string;
  time: number; path: string; status: string;
};
type Preview = {
  head: string; target: string; tree: string; choices: string[]; lineage: string[];
  paths: string[]; collisions: string[]; preview?: string; history: Entry[];
  actions: Record<string, string>;
};
type Result = { restored: string; snapshot: string; history: Entry[] };

export function Recovery({ delivery }: { delivery: string }) {
  const [view, setView] = useState<Preview>();
  const [result, setResult] = useState<Result>();
  const [path, setPath] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function request(target?: string, file = "", apply = false) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const api = new Harness();
      const { token } = await api.request<{ token: string }>("/api/workspace");
      const response = await api.request<Preview | Result>("/api/workspace/recover", {
        delivery, target, path: file, apply, reason, preview: view?.preview,
      }, token);
      if ("restored" in response) {
        setResult(response);
        setReason("");
        setView(undefined);
      } else {
        setResult(undefined);
        setView(response);
        setPath(file);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Recovery unavailable.");
      setView(old => old && { ...old, preview: undefined });
    } finally {
      setBusy(false);
    }
  }
  const history = result?.history ?? view?.history ?? [];
  return <section className="recovery" aria-label="Checkpoint recovery">
    <button className="tool" disabled={busy} onClick={() => request()}>
      {busy ? "Checking delivery…" : view ? "Refresh preview" : "Preview checkpoint restore"}
    </button>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <p role="status">Restored in commit {result.restored.slice(0, 12)}. Run checks before publishing.</p>
      <button className="tool" disabled={busy} onClick={() => request(result.snapshot)}>Preview undo</button>
    </>}
    {view && <fieldset disabled={busy}>
      <legend>Integrated worktree · {view.head.slice(0, 12)}</legend>
      <p>Resume history: {view.lineage.slice().reverse().join(" → ")}</p>
      <label>Checkpoint
        <select value={view.target} onChange={e => request(e.target.value)}>
          {view.choices.map(id => <option key={id} value={id}>{id.slice(0, 12)}{id === view.head ? " · current" : ""}</option>)}
        </select>
      </label>
      <p title={view.tree}>Verified tree · {view.tree.slice(0, 12)}</p>
      {view.paths.length ? <>
        <label>Restore scope
          <select value={path} onChange={e => request(view.target, e.target.value)}>
            <option value="">All changes ({view.paths.length})</option>
            {view.paths.map(name => <option key={name}>{name}</option>)}
          </select>
        </label>
        <p>Changes in this restore:</p>
        <ul>{(path ? [path] : view.paths).map(name => <li key={name}>{view.actions[name]} · <code>{name}</code></li>)}</ul>
        {view.collisions.length > 0 && <p role="alert">Move these untracked files before restoring: {view.collisions.join(", ")}</p>}
        {view.preview && <>
          <p><strong className="trial-passed">Dry run passed</strong> in a temporary checkout. Restore creates a safety snapshot and a new commit. Resume still uses the recorded delivery checkpoint.</p>
          <label>Rollback reason
            <input value={reason} maxLength={500} onChange={e => setReason(e.target.value)} />
          </label>
          <button className="tool restore-action" disabled={!reason.trim()} onClick={() => request(view.target, path, true)}>
            Restore {path ? "selected file" : "all changes"}
          </button>
        </>}
      </> : <p>No file changes at this checkpoint.</p>}
    </fieldset>}
    {!!history.length && <details>
      <summary>Rollback history ({history.length})</summary>
      {history.slice().reverse().map(row => <div key={row.time}>
        <p>{new Date(row.time * 1000).toLocaleString()} · {row.operator} · {row.status}</p>
        <p>{row.path || "All files"} → {row.target.slice(0, 12)} · {row.reason}</p>
        <button className="tool" disabled={busy} onClick={() => request(row.before)}>Preview safety snapshot</button>
      </div>)}
    </details>}
  </section>;
}
