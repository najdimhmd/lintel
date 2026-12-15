export function draftLibrary({ db, context, apply, el, handle, api, notice }) {
  const modal = el("dialog", null, "runtime-sheet");
  modal.dataset.key = "drafts";
  modal.setAttribute("aria-label", "Draft library");
  document.body.append(modal);
  const writer = crypto.randomUUID();
  const revisions = new Map();
  const prefix = "stash:";
  function stash(value, name, sid) {
    const { model, effort } = context();
    return {
      ...value,
      name,
      sid,
      model,
      effort,
      time: Date.now(),
      id: prefix + crypto.randomUUID(),
    };
  }
  async function transaction(fn) {
    const database = await db;
    return new Promise((resolve, reject) => {
      const tx = database.transaction("drafts", "readwrite");
      const store = tx.objectStore("drafts");
      const result = fn(store);
      tx.oncomplete = () => resolve(result?.result);
      tx.onabort = () =>
        reject(tx.error || Error("Draft storage unavailable."));
    });
  }
  function remember(sid, saved) {
    revisions.set(sid, saved?.revision);
  }
  async function save(sid, value) {
    const revision = crypto.randomUUID();
    const expected = revisions.get(sid);
    let conflict = false;
    await transaction((store) => {
      const req = store.get(sid);
      req.onsuccess = () => {
        const old = req.result;
        if (
          old &&
          old.writer !== writer &&
          old.revision !== expected &&
          !value.text &&
          !value.attachments.length
        )
          return;
        if (
          old &&
          old.writer !== writer &&
          old.revision !== expected &&
          (old.text || old.attachments?.length) &&
          old.requestId !== value.requestId
        ) {
          const copy = stash(old, "Other tab · recovered", sid);
          store.put(copy, copy.id);
          conflict = true;
        }
        store.put({ ...value, writer, revision }, sid);
      };
    });
    revisions.set(sid, revision);
    if (conflict)
      notice(
        "Another tab edited this draft. Compare both versions in Draft library.",
      );
  }
  async function show() {
    const { sid, sessions, text, attachments, model, effort } = context();
    const rows = await transaction((store) =>
      store.getAll(IDBKeyRange.bound(prefix, prefix + "\uffff")),
    );
    if (context().sid !== sid) return;
    modal.replaceChildren(el("h2", "Draft library"));
    modal.scrollTop = 0;
    if (!modal.open) modal.showModal();
    const error = el("p");
    error.dataset.formError = "";
    error.hidden = true;
    error.role = "alert";
    const button = (label, action) => {
      const b = el("button", label);
      b.onclick = handle(action);
      return b;
    };
    const input = (label) => {
      const field = el("input");
      field.placeholder = label;
      field.setAttribute("aria-label", label);
      return field;
    };
    const name = input("Draft name");
    name.maxLength = 80;
    const search = input("Search names, text or attachments");
    const list = el("div", null, "stash-list");
    const actions = el("div", null, "runtime-actions");
    const add = button("Stash draft", async () => {
      if (!name.value.trim()) throw Error("Enter a draft name.");
      if (!text.trim() && !attachments.length)
        throw Error("The composer is empty.");
      const entry = stash({ text, attachments }, name.value.trim(), sid);
      await transaction((store) => store.put(entry, entry.id));
      await apply("", []);
      await show();
    });
    actions.append(
      add,
      button("Close", () => modal.close()),
    );
    modal.append(
      el("p", `${model || "Default model"} · ${effort} effort`),
      name,
      actions,
      error,
      search,
      list,
    );
    function draw() {
      list.replaceChildren();
      for (const row of rows
        .filter((r) => r.sid === sid)
        .sort((a, b) => b.time - a.time)) {
        const files = row.attachments.map((f) => f.name).join(", ");
        if (
          ![row.name, row.text, files]
            .join(" ")
            .toLowerCase()
            .includes(search.value.toLowerCase())
        )
          continue;
        const section = el("section");
        const age = Math.floor((Date.now() - row.time) / 60000);
        const when =
          age < 1
            ? "just now"
            : age < 60
              ? `${age}m ago`
              : age < 1440
                ? `${Math.floor(age / 60)}h ago`
                : `${Math.floor(age / 1440)}d ago`;
        section.append(el("strong", `${row.name} · ${when}`));
        const update = async (next) => {
          await transaction((store) =>
            next ? store.put(next, row.id) : store.delete(row.id),
          );
          await show();
        };
        if (row.deleted) {
          section.append(
            button("Recover", () => update({ ...row, deleted: false })),
            button("Delete permanently", () => update(null)),
          );
        } else {
          section.append(
            el(
              "p",
              [row.model || "Default model", row.effort, files]
                .filter(Boolean)
                .join(" · "),
            ),
          );
          const controls = el("div", null, "runtime-actions");
          const detail = el("div");
          controls.append(
            button(
              text || attachments.length ? "Append" : "Restore",
              async () => {
                const merged = [...attachments, ...row.attachments];
                const combined = [text, row.text].filter(Boolean).join("\n\n");
                if (merged.length > 4 || combined.length > 100000)
                  throw Error("Combined draft exceeds the message limit.");
                await apply(combined, merged);
                modal.close();
              },
            ),
            button("Compare", () => {
              detail.replaceChildren(
                el("p", "Composer"),
                el("pre", text || "Empty"),
                el("p", "Saved draft"),
                el("pre", row.text || "Empty"),
              );
            }),
            button("Move", () => {
              const select = el("select");
              select.setAttribute("aria-label", "Destination conversation");
              for (const s of sessions.filter((s) => s.id !== sid))
                select.add(new Option(`${s.title} · ${s.workspace}`, s.id));
              const result = el("p");
              detail.replaceChildren(
                select,
                button("Check references", async () => {
                  const target = select.value;
                  if (!target)
                    throw Error("Create another conversation first.");
                  const check = await api("/api/workspace/draft-check", {
                    target,
                    text: row.text,
                  });
                  if (target !== select.value) return;
                  result.textContent = check.missing.length
                    ? `Missing: ${check.missing.join(", ")}`
                    : `${check.checked} @file references checked. Attachments travel with the draft.`;
                  if (!check.missing.length)
                    result.append(
                      button("Confirm move", () =>
                        update({ ...row, sid: target }),
                      ),
                    );
                }),
                result,
              );
              select.onchange = () => result.replaceChildren();
            }),
            button("Export Markdown", async () => {
              const clean = await api("/api/workspace/draft-check", {
                text: row.text,
              });
              const link = el("a");
              link.download = "draft.md";
              link.href = URL.createObjectURL(
                new Blob(["# Draft\n\n", clean.text, "\n"], {
                  type: "text/markdown",
                }),
              );
              link.click();
              setTimeout(() => URL.revokeObjectURL(link.href), 1000);
            }),
            button("Discard", () => update({ ...row, deleted: true })),
          );
          section.append(controls, detail);
        }
        list.append(section);
      }
      if (!list.children.length)
        list.textContent = "No matching drafts in this conversation.";
    }
    search.oninput = draw;
    draw();
    name.focus();
  }
  return { show, save, remember };
}
