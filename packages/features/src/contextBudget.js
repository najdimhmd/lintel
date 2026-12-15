const size = (text) => Math.ceil(Array.from(text || "").length / 4);
const decode = (file) =>
  new TextDecoder().decode(
    Uint8Array.from(atob(file.data), (c) => c.charCodeAt(0)),
  );
const records = new WeakMap();
function source(file) {
  const saved = records.get(file);
  if (saved?.data === file.data) return saved;
  const text = file.type === "text/plain" ? decode(file) : "";
  const tokens =
    file.type === "text/plain"
      ? size(text) + size(file.name) + 32
      : Math.ceil(((file.width || 1024) * (file.height || 1024)) / 750) +
        size(file.caption);
  const value = { text, tokens, data: file.data };
  records.set(file, value);
  return value;
}
function history(messages) {
  const rows = [];
  for (const m of messages) {
    if (
      m.role !== "user" ||
      !["completed", "failed", "paused", "stopped", "interrupted"].includes(
        m.status,
      )
    )
      continue;
    rows.push(m, ...messages.filter((reply) => reply.run === m.id));
  }
  const line = (m) => `${m.role} (${m.status}): ${m.text}`;
  const recent = rows.slice(-12).map(line).join("\n\n");
  const kept = Array.from(recent).slice(-60000).join("");
  const original = rows.map(line).join("\n\n");
  return {
    kept,
    original,
    dropped: original.slice(0, original.length - kept.length),
    growth: rows
      .filter((m) => m.role === "user")
      .slice(-5)
      .map(
        (m) =>
          size(m.text) +
          messages
            .filter((r) => r.run === m.id)
            .reduce((n, r) => n + size(r.text), 0),
      ),
  };
}
export function contextBudget({ el, handle, api, get, input, meter, commit }) {
  const modal = el("dialog", null, "runtime-sheet");
  modal.id = "budget-dialog";
  modal.setAttribute("aria-label", "Context budget");
  document.body.append(modal);
  const key = () => {
    const { options: o } = get();
    return `lintel.context.${o.provider}.${o.model}.${o.mode}`;
  };
  function settings() {
    const base = get().options.mode === "project" ? 200000 : 128000;
    try {
      const data = JSON.parse(localStorage.getItem(key()));
      if (data?.context_window) return data;
    } catch {}
    return { context_window: base, output_reserve: 16384 };
  }
  let previous, prior;
  function calculate() {
    const { state, options, draft } = get();
    const signature = [
      state?.id,
      state?.updated,
      options.mode,
      state?.messages.length,
    ].join(":");
    if (previous !== signature) {
      previous = signature;
      prior = history(options.mode === "project" ? [] : state?.messages || []);
    }
    const items = [
      ["Instructions", size(state?.memory)],
      ["Conversation", size(prior.kept)],
      ["Prompt", size(input.value)],
    ];
    const config = settings();
    const limit = config.context_window - config.output_reserve;
    let total = items.reduce((sum, row) => sum + row[1], 0),
      over;
    draft.forEach((file) => {
      const { tokens } = source(file);
      if (total <= limit && total + tokens > limit) over = file;
      total += tokens;
      items.push([file.name, tokens]);
    });
    return { items, prior, limit, total, over, config };
  }
  function update() {
    const { total, limit, over } = calculate();
    meter.hidden = total < limit * 0.75;
    meter.textContent =
      total > limit
        ? `~${total - limit} tokens over budget${over ? " · " + over.name : ""}`
        : `~${total} / ${limit} tokens`;
    document
      .querySelectorAll("#attachment-list .attachment")
      .forEach((box, i) =>
        box.classList.toggle("over-budget", !!over && get().draft[i] === over),
      );
  }
  const button = (label, fn) => {
    const node = el("button", label);
    node.onclick = handle(fn);
    return node;
  };
  function show() {
    const { state, options, draft } = get();
    const { items, prior, limit, total, over, config } = calculate();
    const error = el("p");
    error.dataset.formError = "";
    error.hidden = true;
    error.role = "alert";
    const heading = el("div", null, "panel-heading");
    heading.append(
      el("h2", "Context budget"),
      button("Close", () => modal.close()),
    );
    modal.replaceChildren(
      heading,
      error,
      el(
        "p",
        `${options.model} · ${total > limit ? `${total - limit} over` : `${limit - total} left`} · ${total} estimated input tokens`,
      ),
      el(
        "p",
        "Approximate: 4 characters per token. Tool definitions and provider overhead vary.",
      ),
    );
    const bar = el("progress");
    bar.max = limit;
    bar.value = total;
    bar.setAttribute("aria-label", "Estimated input");
    modal.append(bar);
    for (const [name, n] of items)
      modal.append(
        el(
          "div",
          `${name} · ${n} tokens${over?.name === name ? " · exceeds budget" : ""}`,
        ),
      );
    const group = el("div", null, "runtime-actions");
    const fields = Object.entries(config).map(([name, value]) => {
      const label = el(
        "label",
        name === "context_window" ? "Model window" : "Output reserve",
      );
      const field = el("input");
      field.type = "number";
      field.value = value;
      label.append(field);
      group.append(label);
      return field;
    });
    modal.append(
      group,
      button("Save model budget", () => {
        const [context_window, output_reserve] = fields.map(
          (f) => f.valueAsNumber,
        );
        if (
          !Number.isInteger(context_window) ||
          context_window < 4096 ||
          context_window > 2000000 ||
          !Number.isInteger(output_reserve) ||
          output_reserve < 0 ||
          output_reserve > context_window - 1024
        )
          throw Error(
            "Use a 4,096–2,000,000 token window and leave 1,024 tokens for input.",
          );
        localStorage.setItem(
          key(),
          JSON.stringify({ context_window, output_reserve }),
        );
        update();
        show();
      }),
    );
    if (prior.growth.length)
      modal.append(
        el(
          "p",
          "Recent turns, tokens added: " +
            prior.growth.map((n) => "+" + n).join(" → "),
        ),
      );
    const details = el("details");
    details.append(
      el("summary", `Dropped history · ${size(prior.dropped)} tokens`),
      el("pre", prior.dropped || "Nothing dropped."),
    );
    modal.append(details);
    for (const file of draft) {
      const text = source(file).text;
      if (!text) continue;
      const lines = text.split("\n");
      const symbols = [...new Set(input.value.match(/[A-Za-z_]\w{3,}/g) || [])];
      const at = lines.findIndex((line) =>
        symbols.some((s) => line.includes(s)),
      );
      if (at < 0 || lines.length <= 11) continue;
      const excerpt = lines.slice(Math.max(0, at - 5), at + 6).join("\n");
      const preview = el("details");
      preview.append(
        el(
          "summary",
          `${file.name} · match on line ${at + 1} · ${size(excerpt)} tokens`,
        ),
        el("pre", excerpt),
        button("Use excerpt", async () => {
          file.data = btoa(
            Array.from(new TextEncoder().encode(excerpt), (n) =>
              String.fromCharCode(n),
            ).join(""),
          );
          delete file.parts;
          delete file.range;
          await commit();
          show();
        }),
      );
      modal.append(preview);
    }
    if (state) {
      const memory = el("textarea");
      memory.value = state.memory || "";
      memory.maxLength = 4000;
      memory.setAttribute("aria-label", "Pinned project instructions");
      const count = el("p");
      const compare = () => {
        count.textContent = `Pinned summary: ${size(memory.value)} tokens · original transcript: ${size(prior.original)}`;
      };
      memory.oninput = compare;
      compare();
      modal.append(
        el("h3", "Pinned project instructions"),
        el(
          "p",
          "Project memory stays outside trimmed history and applies to all chats in this folder.",
        ),
        memory,
        count,
        button("Save pinned instructions", async () => {
          const value = await api(`/api/workspace/${state.id}/memory`, {
            previous: state.memory || "",
            text: memory.value,
          });
          if (get().state?.id === state.id) get().state.memory = value.memory;
          update();
          count.textContent = "Saved to project memory.";
        }),
      );
    }
    if (!modal.open) modal.showModal();
  }
  meter.onclick = show;
  return { update, settings, show };
}
