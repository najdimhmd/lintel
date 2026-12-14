import { useRef, useState, useLayoutEffect } from "react";
import { createPortal } from "react-dom";
import { Button } from "@overbuilt/ui";
import { Icon } from "@overbuilt/icons";
import { runConfig } from "./workspaceState";

import { providers, catalog, enabled, loadModels } from "./Providers";
const levels: Record<string, string> = {
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "Extra high",
  max: "Max",
};
const storageKey = "lintel.model-favorites.v1";
type Model = { provider: string; id: string };
const key = (m: Model) => JSON.stringify([m.provider, m.id]);
function favorites(): Model[] {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    return saved.filter(
      (m: Model) =>
        m && Object.hasOwn(providers, m.provider) && typeof m.id === "string",
    );
  } catch {
    return [];
  }
}
function name(id: string) {
  return id
    .replace(
      /^claude-(\w+)-(\d+)-(\d+)$/,
      (_, family, a, b) =>
        "Claude " +
        family[0].toUpperCase() +
        family.slice(1) +
        " " +
        a +
        "." +
        b,
    )
    .replace(/^gpt-/, "GPT-");
}
export function effortChoices(provider: string, id: string) {
  return catalog.current()[provider]?.models[id] ?? [];
}
function Mark({ provider }: { provider: string }) {
  return (
    <span className="provider-mark" data-provider={provider} aria-hidden="true">
      {providers[provider]?.mark}
    </span>
  );
}
export function ModelPicker() {
  const config = runConfig.useValue();
  const [saved, setSaved] = useState(favorites);
  const [provider, setProvider] = useState(config.provider);
  const [query, setQuery] = useState("");
  const [more, setMore] = useState(false);
  const [open, setOpen] = useState(false);
  const popup = useRef<HTMLDivElement>(null),
    trigger = useRef<HTMLButtonElement>(null),
    search = useRef<HTMLInputElement>(null);
  const current = { provider: config.provider, id: config.id };
  const choices = effortChoices(current.provider, current.id);
  const entries = catalog.useValue(),
    active = enabled.useValue();
  useLayoutEffect(() => {
    if (active.includes(config.provider) && config.provider === "claude-code")
      void loadModels(config.provider);
    if (!open) return;
    if (!provider && active.length) setProvider(active[0]);
    for (const id of active)
      if (
        provider === id ||
        (provider === "favorites" && saved.some((m) => m.provider === id))
      )
        void loadModels(id);
  }, [open, active, provider, saved, config.provider]);
  const models = active
    .flatMap((id) =>
      Object.keys(entries[id]?.models ?? {}).map((model) => ({
        provider: id,
        id: model,
      })),
    )
    .filter((m) =>
      provider === "favorites"
        ? saved.some((x) => key(x) === key(m))
        : m.provider === provider,
    );
  const filtered = models.filter((m) =>
    (name(m.id) + " " + m.id + " " + providers[m.provider]?.name)
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  );
  const visible =
    more || query || filtered.findIndex((m) => key(m) === key(current)) >= 4
      ? filtered
      : filtered.slice(0, 4);
  function toggleFavorite(m: Model) {
    const next = saved.some((x) => key(x) === key(m))
      ? saved.filter((x) => key(x) !== key(m))
      : [...saved, m];
    setSaved(next);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
    } catch {
      /* Keep favorites for this page. */
    }
  }
  function select(m: Model) {
    if (m.provider === "local" && current.provider !== "local") {
      advanced("local");
      return;
    }
    const available = effortChoices(m.provider, m.id);
    config.select(
      m.provider,
      m.id,
      available.includes(config.effort)
        ? config.effort
        : available.includes("high")
          ? "high"
          : (available[0] ?? "none"),
    );
  }
  function advanced(next?: string) {
    popup.current?.hidePopover();
    config.advanced(next);
  }
  function browse(id: string) {
    setProvider(id);
    setQuery("");
    setMore(false);
    search.current?.focus();
  }
  useLayoutEffect(() => {
    if (!open) return;
    const el = popup.current!,
      button = trigger.current!;
    function position() {
      const rect = button.getBoundingClientRect();
      const left = Math.max(
        8,
        Math.min(
          innerWidth - el.offsetWidth - 8,
          rect.right - el.offsetWidth + 14,
        ),
      );
      const top = Math.max(
        8,
        Math.min(
          innerHeight - el.offsetHeight - 8,
          rect.top - el.offsetHeight - 8,
        ),
      );
      el.style.left = left + "px";
      el.style.top = top + "px";
    }
    position();
    search.current?.focus({ preventScroll: true });
    window.addEventListener("resize", position);
    return () => window.removeEventListener("resize", position);
  }, [open]);
  return (
    <>
      <Button
        id="model-trigger"
        ref={trigger}
        popoverTarget="model-picker"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={"Choose model, " + config.model}
        title={config.summary}
      >
        {active.includes(current.provider) && (
          <Mark provider={current.provider} />
        )}
        <span className="model-short">
          {active.includes(current.provider) ? config.model : "Choose model"}
        </span>
        {active.includes(current.provider) && choices.length > 0 && (
          <span className="effort-short">{levels[config.effort]}</span>
        )}
        <Icon name="down" />
      </Button>
      {createPortal(
        <div
          ref={popup}
          id="model-picker"
          role="dialog"
          aria-label="Choose model"
          popover="auto"
          onToggle={(e) => {
            const showing = e.currentTarget.matches(":popover-open");
            if (showing)
              browse(
                saved.some((m) => active.includes(m.provider))
                  ? "favorites"
                  : active.includes(config.provider)
                    ? config.provider
                    : (active[0] ?? ""),
              );
            setOpen(showing);
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if ((e.metaKey || e.ctrlKey) && /^[1-9]$/.test(e.key)) {
              const item = visible[Number(e.key) - 1];
              if (item) {
                e.preventDefault();
                select(item);
              }
              return;
            }
            if (e.key === "Escape") {
              e.preventDefault();
              popup.current?.hidePopover();
              trigger.current?.focus();
              return;
            }
            if (
              e.key === "Enter" &&
              e.target === search.current &&
              visible[0]
            ) {
              e.preventDefault();
              select(visible[0]);
              return;
            }
            if (!["ArrowUp", "ArrowDown"].includes(e.key)) return;
            const rows = Array.from(
              e.currentTarget.querySelectorAll<HTMLElement>(
                (e.target as HTMLElement).closest(".reasoning")
                  ? ".reasoning button"
                  : "input,.pick-model",
              ),
            );
            if (!rows.length) return;
            e.preventDefault();
            const index = rows.indexOf(e.target as HTMLElement);
            rows[
              (index + (e.key === "ArrowDown" ? 1 : -1) + rows.length) %
                rows.length
            ].focus();
          }}
        >
          <div className="model-body">
            <nav aria-label="Model providers" className="provider-rail">
              <Button
                aria-label="Favorites"
                title="Favorites"
                aria-pressed={provider === "favorites"}
                onClick={() => browse("favorites")}
              >
                <Icon name="star" />
              </Button>
              {Object.entries(providers)
                .filter(([id]) => active.includes(id))
                .map(([id, p]) => (
                  <Button
                    key={id}
                    aria-label={p.name}
                    title={p.name}
                    aria-pressed={provider === id}
                    onClick={() => browse(id)}
                  >
                    <Mark provider={id} />
                  </Button>
                ))}
              <Button
                aria-label="Manage providers"
                title="Manage providers"
                onClick={() => {
                  popup.current?.hidePopover();
                  document.dispatchEvent(
                    new CustomEvent("open-settings", { detail: "Providers" }),
                  );
                }}
              >
                <Icon name="plus" />
              </Button>
            </nav>
            <div className="model-list">
              <label className="picker-search">
                <Icon name="find" />
                <input
                  ref={search}
                  type="search"
                  placeholder="Search models…"
                  aria-label="Search models"
                  value={query}
                  onChange={(e) => setQuery(e.currentTarget.value)}
                />
              </label>
              <div className="model-results">
                {visible.map((m, i) => {
                  const selected = key(m) === key(current),
                    starred = saved.some((x) => key(x) === key(m));
                  return (
                    <div
                      key={key(m)}
                      className="model-row"
                      data-selected={selected}
                    >
                      <Button
                        className="pick-model"
                        aria-pressed={selected}
                        title={providers[m.provider].name + " · " + m.id}
                        onClick={() => select(m)}
                      >
                        <Mark provider={m.provider} />
                        <span>{name(m.id)}</span>
                        {selected && <Icon name="ok" />}
                      </Button>
                      <Button
                        className="star-model"
                        aria-label={"Favorite " + name(m.id)}
                        aria-pressed={starred}
                        onClick={() => toggleFavorite(m)}
                      >
                        <Icon name="star" />
                      </Button>
                      {i < 9 && (
                        <kbd>
                          {/Mac/.test(navigator.platform) ? "⌘" : "Ctrl "}
                          {i + 1}
                        </kbd>
                      )}
                    </div>
                  );
                })}
                {!visible.length && (
                  <p>
                    {query
                      ? "No matching models"
                      : provider === "favorites"
                        ? "Star a model to save it here."
                        : entries[provider]?.loading
                          ? "Loading models…"
                          : entries[provider]?.error ||
                            "Enable a provider in Settings."}
                  </p>
                )}
                {visible.length < filtered.length && (
                  <Button onClick={() => setMore(true)}>Show more</Button>
                )}
              </div>
            </div>
            <div className="reasoning">
              <header>
                Reasoning<small>{config.model}</small>
              </header>
              {choices.map((level) => (
                <Button
                  key={level}
                  aria-pressed={config.effort === level}
                  onClick={() =>
                    config.select(current.provider, current.id, level)
                  }
                >
                  {levels[level]}
                  {config.effort === level && <Icon name="ok" />}
                </Button>
              ))}
              {!choices.length && <p>Provider default</p>}
            </div>
          </div>
          <div className="picker-footer">
            <Button onClick={() => advanced()}>
              <Icon name="sliders" />
              Run options
            </Button>
            <Button onClick={() => advanced()}>
              <Icon name="shield" />
              {config.access}
            </Button>
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}
