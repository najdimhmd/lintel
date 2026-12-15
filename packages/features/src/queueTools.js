export function queueTools({ el, handle, api, current, refresh }) {
  const modal = el("dialog", null, "runtime-sheet");
  modal.setAttribute("aria-label", "Queued work");
  modal.id = "queued-work";
  document.body.append(modal);
  let signature = "",
    dirty = false;
  const version = (state) =>
    JSON.stringify([
      state.id,
      state.status,
      state.queue,
      state.messages
        .filter((m) => m.status === "queued")
        .map((m) => [m.held, m.branch_change, m.requires, m.expires, m.text]),
    ]);
  modal.oninput = () => {
    dirty = true;
  };
  window.addEventListener("lintel-queue", () => {
    if (!modal.open || !current() || version(current()) === signature) return;
    if (!dirty) show();
    else
      modal.querySelector("[role=alert]").textContent =
        "Queue changed. Save your edit or reopen to refresh.";
  });
  const button = (label, fn) => {
    const node = el("button", label);
    node.onclick = handle(fn);
    return node;
  };
  function show() {
    const state = current();
    if (!state) throw Error("Choose a conversation first.");
    signature = version(state);
    dirty = false;
    const turns = state.messages.filter((m) => m.role === "user");
    const rows = state.queue.map((key) => turns.find((m) => m.id === key));
    const failures = turns.filter(
      (m) => m.status === "failed" && !m.retried_as && m.options,
    );
    const times = turns.filter((m) => m.duration > 0).slice(-5);
    const average =
      times.reduce((sum, m) => sum + m.duration, 0) / times.length;
    const error = el("p");
    error.dataset.formError = "";
    error.role = "alert";
    error.hidden = true;
    const updates = el("small");
    updates.role = "alert";
    const header = el("div", null, "panel-heading");
    header.append(
      el("h2", `Queued work (${rows.length})`),
      button("Close", () => modal.close()),
    );
    modal.replaceChildren(header, updates, error);
    if (!modal.open) modal.showModal();
    if (!rows.length && !failures.length)
      modal.append(el("p", "Nothing waiting."));
    async function post(route, body) {
      if (current()?.id !== state.id)
        throw Error("Conversation changed. Reopen queued work.");
      await api(`/api/workspace/${state.id}/${route}`, body);
      await refresh();
      if (modal.open && current()?.id === state.id) show();
    }
    if (
      rows.length &&
      !["running", "queued", "pausing", "stopping", "detached"].includes(
        state.status,
      ) &&
      !state.control
    ) {
      modal.append(button("Resume queue", () => post("resume", {})));
    }
    let ahead = state.status === "running" ? 1 : 0;
    for (const turn of [...rows, ...failures]) {
      const section = el("section");
      modal.append(section);
      const act = (action, value) =>
        post("queue", { run: turn.id, action, value });
      const settings = el("details");
      const opts = turn.options || {};
      settings.append(
        el("summary", "Captured settings"),
        el(
          "p",
          [
            "provider",
            "model",
            "effort",
            "mode",
            "execution",
            "approval",
            "budget",
          ]
            .filter((k) => opts[k] != null)
            .map((k) => `${k}: ${opts[k]}`)
            .join(" · "),
        ),
      );
      if (turn.status === "failed") {
        section.append(
          el("p", `Failed · ${turn.text.slice(0, 120)}`),
          settings,
          button("Retry in queue", () => act("retry")),
        );
        continue;
      }
      const dependency = turns.find((m) => m.id === turn.requires);
      const blocked =
        turn.held ||
        turn.branch_change ||
        (dependency && dependency.status !== "completed");
      const wait = blocked
        ? "Waiting"
        : average
          ? `About ${Math.ceil(average * ahead)}s wait`
          : "No timing history";
      section.append(el("strong", `#${rows.indexOf(turn) + 1} · ${wait}`));
      if (!blocked) ahead++;
      if (turn.branch_change) {
        section.append(
          el(
            "p",
            `Branch changed: ${turn.queued_branch || "(no branch)"} → ${turn.branch_change}`,
          ),
          button(`Confirm ${turn.branch_change}`, () =>
            act("confirm", turn.branch_change),
          ),
        );
      }
      const prompt = el("textarea");
      prompt.setAttribute("aria-label", "Queued prompt");
      prompt.value = turn.text;
      const actions = el("div", null, "runtime-actions");
      actions.append(
        button("Save prompt", () => act("edit", prompt.value)),
        button("Move to front", () => act("front")),
        button(turn.held ? "Release" : "Pause", () =>
          act(turn.held ? "release" : "hold"),
        ),
      );
      const requires = el("select");
      requires.setAttribute("aria-label", "Prerequisite");
      requires.add(new Option("No prerequisite", ""));
      for (const other of turns.filter(
        (m) =>
          m !== turn &&
          (["running", "queued", "completed"].includes(m.status) ||
            m === dependency),
      )) {
        requires.add(
          new Option(`${other.text.slice(0, 60)} · ${other.status}`, other.id),
        );
      }
      requires.value = turn.requires || "";
      requires.onchange = handle(() => act("requires", requires.value));
      const until = el("input");
      until.type = "datetime-local";
      if (turn.expires) {
        const date = new Date(turn.expires * 1000);
        until.value = new Date(
          date.getTime() - date.getTimezoneOffset() * 60000,
        )
          .toISOString()
          .slice(0, 16);
      }
      const label = el("label", "Expire before dispatch");
      label.append(until);
      const discard = button("Discard", () => {
        discard.textContent = "Confirm discard with dependents";
        discard.onclick = handle(() => act("discard"));
      });
      section.append(
        prompt,
        actions,
        settings,
        el("p", "Prerequisite"),
        requires,
        label,
        button("Save expiry", () =>
          act(
            "expires",
            until.value ? new Date(until.value).getTime() / 1000 : null,
          ),
        ),
        discard,
      );
    }
    modal.scrollTop = 0;
  }
  return show;
}
