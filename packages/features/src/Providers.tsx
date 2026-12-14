import { useEffect, useState } from "react";
import { Harness } from "@overbuilt/sdk";
import { Button } from "@overbuilt/ui";
import { live } from "./live";
import { runConfig } from "./workspaceState";

export const providers: Record<
  string,
  { name: string; mark: string; setup: string }
> = {
  "claude-code": {
    name: "Claude subscription",
    mark: "CL",
    setup: "Sign in with Claude Code on this machine.",
  },
  anthropic: {
    name: "Anthropic API",
    mark: "A",
    setup: "Set ANTHROPIC_API_KEY in the Harness environment.",
  },
  openai: {
    name: "OpenAI API",
    mark: "AI",
    setup: "Set OPENAI_API_KEY in the Harness environment.",
  },
  openrouter: {
    name: "OpenRouter",
    mark: "OR",
    setup: "Set OPENROUTER_API_KEY in the Harness environment.",
  },
  local: {
    name: "Local endpoint",
    mark: "LC",
    setup: "Set the localhost endpoint in Run options.",
  },
  scripted: {
    name: "Offline test",
    mark: "T",
    setup: "Runs scripted responses offline.",
  },
};
type Entry = {
  models: Record<string, string[]>;
  version?: string;
  error?: string;
  loading?: boolean;
};
type Workspace = { token: string; configuration: { enabled: string[] } };
const api = new Harness();
const storage = "lintel.provider-visibility";
let overrides: Record<string, boolean> = {};
try {
  overrides = JSON.parse(localStorage.getItem(storage) || "{}") ?? {};
} catch {}
let token = "",
  configured: string[] = [],
  endpoint = "";
export const catalog = live<Record<string, Entry>>({});
export const enabled = live<string[]>([]);
export function wasEnabled(id: string) {
  return overrides[id] === true;
}
function update() {
  enabled.publish(
    Object.keys(providers).filter(
      (id) => overrides[id] ?? configured.includes(id),
    ),
  );
}
export function toggle(id: string, on: boolean) {
  overrides = { ...overrides, [id]: on };
  try {
    localStorage.setItem(storage, JSON.stringify(overrides));
  } catch {}
  update();
}
export function configure(
  value: Workspace,
  options?: { provider: string; base_url: string },
) {
  token = value.token;
  configured = [...value.configuration.enabled];
  if (options) {
    configured.push(options.provider);
    endpoint = options.base_url;
  }
  update();
}
export function setEndpoint(url: string) {
  if (endpoint === url) return;
  endpoint = url;
  const next = { ...catalog.current() };
  delete next.local;
  catalog.publish(next);
}
export async function loadModels(id: string, force = false) {
  const previous = catalog.current()[id];
  if (
    !token ||
    !enabled.current().includes(id) ||
    previous?.loading ||
    (previous && !force)
  )
    return;
  const pending = { models: {}, loading: true };
  catalog.publish({ ...catalog.current(), [id]: pending });
  let entry: Entry;
  try {
    entry = await api.request<Entry>(
      "/api/workspace/models",
      { provider: id, base_url: id === "local" ? endpoint : undefined },
      token,
    );
  } catch {
    entry = {
      models: {},
      error: "Unable to load models. Check setup and refresh.",
    };
  }
  if (catalog.current()[id] === pending)
    catalog.publish({ ...catalog.current(), [id]: entry });
}
export function Providers() {
  const active = enabled.useValue(),
    results = catalog.useValue();
  const [selected, select] = useState(runConfig.current().provider);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!token)
      api
        .request<Workspace>("/api/workspace")
        .then((value) => {
          if (!token) {
            configure(value);
            select(value.configuration.enabled[0]);
          }
        })
        .catch(() => setError("Provider settings require a local workspace."));
  }, []);
  useEffect(() => {
    if (active.includes(selected)) void loadModels(selected);
  }, [selected, active]);
  const status = (id: string) =>
    !active.includes(id)
      ? "Hidden"
      : results[id]?.error
        ? "Check setup"
        : results[id]?.loading
          ? "Checking…"
          : results[id]
            ? Object.keys(results[id].models).length + " models"
            : "Enabled";
  const entry = results[selected],
    on = active.includes(selected);
  return (
    <>
      <h2>
        Providers
        <Button
          disabled={!on || entry?.loading}
          onClick={() => loadModels(selected, true)}
        >
          Refresh models
        </Button>
      </h2>
      {error || (
        <div className="group connections">
          <div>
            {Object.entries(providers).map(([id, p]) => (
              <div key={id} data-selected={selected === id}>
                <Button
                  aria-pressed={selected === id}
                  onClick={() => select(id)}
                >
                  <b>{p.mark}</b>
                  <span>
                    {p.name}
                    <small>{status(id)}</small>
                  </span>
                </Button>
                <Button
                  role="switch"
                  aria-checked={active.includes(id)}
                  aria-label={"Show " + p.name + " in model picker"}
                  onClick={() => {
                    select(id);
                    toggle(id, !active.includes(id));
                  }}
                />
              </div>
            ))}
          </div>
          <section>
            <strong>{providers[selected]?.name}</strong>{" "}
            {on && entry?.version && <small>v{entry.version}</small>}
            <h3>Status</h3>
            {on
              ? entry?.error || status(selected)
              : "Hidden from the model picker on this device."}
            <h3>Setup</h3>
            {providers[selected]?.setup}
            {on && entry && Object.keys(entry.models).length > 0 && (
              <>
                <h3>Available models</h3>
                {Object.keys(entry.models).map((id) => (
                  <div key={id}>
                    <code>{id}</code>
                  </div>
                ))}
              </>
            )}
          </section>
        </div>
      )}
    </>
  );
}
