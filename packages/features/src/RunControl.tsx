import { useState } from "react";
import { Harness, type RunAction } from "@overbuilt/sdk";
import { live } from "./live";

export const buildAction = live<RunAction | null>(null);

export function actionLabel(control: RunAction) {
  if (control.action === "pausing") return "Pausing…";
  if (control.action === "pause") return "Pause";
  if (control.review) return "Resume + 1 review";
  return control.project ? "Resume project" : "Continue task";
}

export async function changeRun(control: RunAction, token?: string) {
  if (control.action === "pausing") return;
  if (control.action === "resume" && !control.project) {
    const limit = control.budget ? "Budget for this run: $" + control.budget : "No spending limit";
    if (!confirm("Continue in a new run using the conversation and saved files? An interrupted command may repeat. " + limit + ".")) return;
  }
  if (control.review && !confirm("Allow one more independent review and resume this project? The existing spending limit stays in effect.")) return;
  const client = new Harness();
  const auth = token ?? (await client.request<{token:string}>("/api/workspace")).token;
  return client.request("/api/workspace/" + control.session + "/" + control.action,
    {run: control.run, extra_review: control.review, request_id: crypto.randomUUID().replaceAll("-", "")}, auth);
}

export function RunControl({control, token, refresh}: {
  control: RunAction;
  token?: string;
  refresh?: () => Promise<void>;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function apply() {
    if (pending) return;
    setPending(true);
    setError("");
    try {
      if (await changeRun(control, token)) await refresh?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPending(false);
    }
  }
  const pause = control.action !== "resume";
  return <div className="run-control">
    <button type="button" disabled={pending || control.action === "pausing"} onClick={apply}
      title={pause ? "Pause and keep queued messages" : "Continue from saved work"}>
      <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
        <path d={pause ? "M3 2h3.5v12H3zM9.5 2H13v12H9.5z" : "M3 1.5v13L14 8z"} />
      </svg>
      {pending ? (pause ? "Pausing…" : "Resuming…") : actionLabel(control)}
    </button>
    {error && <span role="alert">{error}</span>}
  </div>;
}

export function BuildControl() {
  const control = buildAction.useValue();
  return control && <RunControl key={control.run + control.action} control={control} />;
}
