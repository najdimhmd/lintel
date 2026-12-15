const imageLimit = 4000000,
  textLimit = 100000;
const bytes = (data) =>
  Math.floor((data.length * 3) / 4) -
  (data.endsWith("==") ? 2 : data.endsWith("=") ? 1 : 0);
const encode = (blob) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",")[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
async function pixels(blob, rect) {
  const bitmap = await createImageBitmap(blob);
  const [x, y, width, height] = rect || [0, 0, bitmap.width, bitmap.height];
  try {
    if (
      width * height > 32000000 ||
      width < 1 ||
      height < 1 ||
      x < 0 ||
      y < 0 ||
      x + width > bitmap.width ||
      y + height > bitmap.height
    )
      throw Error("Choose a crop inside the image, up to 32 megapixels.");
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    canvas
      .getContext("2d")
      .drawImage(bitmap, x, y, width, height, 0, 0, width, height);
    const type = blob.type === "image/jpeg" ? "image/jpeg" : "image/png";
    const data = canvas.toDataURL(type, 0.94).split(",")[1];
    if (!data || bytes(data) > imageLimit)
      throw Error("Converted image exceeds 4 MB. Use a smaller image.");
    return { width, height, type, data };
  } finally {
    bitmap.close();
  }
}
function pages(text) {
  if (text.includes("\f")) return text.split("\f");
  const lines = text.split("\n"),
    chunks = [];
  for (let i = 0; i < lines.length; i += 60)
    chunks.push(lines.slice(i, i + 60).join("\n"));
  return chunks;
}
async function convert(file) {
  const image = /^image\/(png|jpeg|webp|gif)$/.test(file.type);
  if (
    !image &&
    !/\.(txt|md|json|csv|log|py|js|ts|toml|ya?ml)$/i.test(file.name)
  )
    throw Error("Use PNG, JPEG, GIF, WebP or a UTF-8 text file.");
  if (file.size > imageLimit) throw Error("Choose a file up to 4 MB.");
  const raw = await file.arrayBuffer();
  const hash = Array.from(
    new Uint8Array(await crypto.subtle.digest("SHA-256", raw)),
    (v) => v.toString(16).padStart(2, "0"),
  ).join("");
  const base = { hash, name: file.name };
  if (image) return { ...base, ...(await pixels(file)) };
  const text = new TextDecoder("utf-8", { fatal: true }).decode(raw);
  const parts = pages(text);
  if (parts.length === 1 && file.size > textLimit)
    throw Error("Text must fit within 100 KB per selection.");
  return {
    ...base,
    type: "text/plain",
    data: await encode(file),
    ...(parts.length > 1 ? { parts, range: [1, parts.length] } : {}),
  };
}
export function attachmentTools({ el, handle, get, commit, notice }) {
  const failed = new Map();
  const sources = new WeakMap();
  const dialog = el("dialog", null, "runtime-sheet");
  dialog.setAttribute("aria-label", "Edit attachment");
  const action = (label, fn) => {
    const button = el("button", label);
    button.type = "button";
    button.onclick = handle(fn);
    return button;
  };
  async function add(files) {
    const { sid, draft } = get();
    for (const file of Array.from(files)) {
      try {
        const item = await convert(file);
        if (get().draft !== draft || get().sid !== sid) return;
        failed.delete(file);
        if (draft.some((f) => f.hash === item.hash)) {
          notice(`Already attached: ${file.name}`);
          continue;
        }
        const old = draft.find((f) => f.name === item.name);
        if (old) {
          old.changed = true;
          old.replacement = item;
          notice(`${item.name} changed. Choose which version to keep.`);
        } else {
          if (draft.length >= 4)
            throw Error("Attach at most four files per message.");
          draft.push(item);
        }
        sources.set(item, file);
      } catch (error) {
        failed.set(file, { sid, message: error.message });
      }
    }
    await commit();
  }
  function edit(file) {
    const { draft } = get();
    const error = el("p");
    error.dataset.formError = "";
    error.role = "alert";
    error.hidden = true;
    const controls = el("div", null, "runtime-actions");
    dialog.replaceChildren(el("h2", file.name), error);
    function field(label, value, type = "number") {
      const wrap = el("label", label),
        input = el("input");
      input.type = type;
      input.value = value;
      input.required = type === "number";
      input.min = "0";
      wrap.append(input);
      controls.append(wrap);
      return input;
    }
    const pending = {};
    let transform = async () => {};
    if (file.width) {
      const preview = el("img");
      preview.src = `data:${file.type};base64,${file.data}`;
      preview.alt = file.name;
      preview.style.cssText = "max-width:100%;max-height:25dvh";
      dialog.append(
        preview,
        el(
          "p",
          `${file.width} × ${file.height} px · Metadata removed. Crop in pixels.`,
        ),
      );
      const caption = field("Caption", file.caption || "", "text");
      caption.maxLength = 300;
      const initial = [0, 0, file.width, file.height];
      const inputs = ["Left", "Top", "Width", "Height"].map((label, i) =>
        field(label, initial[i]),
      );
      transform = async () => {
        pending.caption = caption.value.trim();
        const rect = inputs.map((input) => input.valueAsNumber);
        if (rect.some((v) => !Number.isInteger(v)))
          throw Error("Enter whole pixel values.");
        if (rect.some((v, i) => v !== initial[i])) {
          const blob = new Blob(
            [Uint8Array.from(atob(file.data), (c) => c.charCodeAt(0))],
            { type: file.type },
          );
          Object.assign(pending, await pixels(blob, rect));
        }
      };
    } else if (file.parts) {
      dialog.append(
        el(
          "p",
          `${file.parts.length} pages · page breaks or 60 lines per page. Select up to 100 KB.`,
        ),
      );
      const start = field("First page", file.range[0]),
        end = field("Last page", file.range[1]);
      transform = async () => {
        const a = start.valueAsNumber,
          b = end.valueAsNumber;
        if (
          !Number.isInteger(a) ||
          !Number.isInteger(b) ||
          a < 1 ||
          b < a ||
          b > file.parts.length
        )
          throw Error("Select a valid page range.");
        const blob = new Blob([file.parts.slice(a - 1, b).join("\n")]);
        if (blob.size > textLimit)
          throw Error("Select fewer pages to stay within 100 KB.");
        pending.data = await encode(blob);
        pending.range = [a, b];
      };
    }
    const buttons = el("div", null, "runtime-actions");
    buttons.append(
      action("Save attachment", async () => {
        await transform();
        if (get().draft !== draft || !draft.includes(file)) return;
        Object.assign(file, pending);
        await commit();
        dialog.close();
      }),
      action("Cancel", () => dialog.close()),
    );
    if (!dialog.isConnected) document.body.append(dialog);
    dialog.append(controls, buttons);
    dialog.showModal();
  }
  function draw() {
    const { draft, sid } = get();
    const list = document.getElementById("attachment-list");
    list.replaceChildren();
    function move(from, to) {
      if (
        from < 0 ||
        from >= draft.length ||
        to < 0 ||
        to >= draft.length ||
        from === to
      )
        return;
      draft.splice(to, 0, draft.splice(from, 1)[0]);
      void commit();
      list.querySelectorAll(".attachment")[to]?.focus();
    }
    draft.forEach((file, i) => {
      const box = el("div", null, "attachment");
      box.tabIndex = 0;
      box.draggable = true;
      box.title = "Drag or use Alt+← / → to reorder";
      box.ondragstart = (e) =>
        e.dataTransfer.setData("application/x-lintel-index", String(i));
      box.ondragover = (e) => e.preventDefault();
      box.ondrop = (e) => {
        const index = e.dataTransfer.getData("application/x-lintel-index");
        if (index === "") return;
        e.preventDefault();
        e.stopPropagation();
        move(Number(index), i);
      };
      box.onkeydown = (e) => {
        if (!e.altKey || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
        e.preventDefault();
        move(i, i + (e.key === "ArrowLeft" ? -1 : 1));
      };
      if (file.type.startsWith("image/")) {
        const image = el("img");
        image.src = `data:${file.type};base64,${file.data}`;
        image.alt = file.name;
        box.append(image);
      }
      const detail = file.width
        ? `${file.width} × ${file.height}`
        : file.range
          ? `Pages ${file.range.join("–")}`
          : "";
      box.append(
        el(
          "span",
          [file.name, detail, file.caption].filter(Boolean).join(" · "),
        ),
      );
      if (file.width || file.parts)
        box.append(action("Edit", () => edit(file)));
      if (file.changed) {
        box.append(el("strong", "Changed"));
        if (file.replacement)
          box.append(
            action("Update", () => {
              draft[i] = file.replacement;
              return commit();
            }),
          );
        box.append(
          action("Keep copy", () => {
            delete file.changed;
            delete file.replacement;
            sources.delete(file);
            return commit();
          }),
        );
      }
      const remove = action("×", () => {
        draft.splice(i, 1);
        return commit();
      });
      remove.setAttribute("aria-label", "Remove " + file.name);
      box.append(remove);
      list.append(box);
    });
    for (const [file, error] of failed) {
      if (error.sid !== sid) continue;
      const row = el("div", `${file.name}: ${error.message}`, "attachment");
      row.append(
        action("Retry", () => add([file])),
        action("Dismiss", () => {
          failed.delete(file);
          draw();
        }),
      );
      list.append(row);
    }
    if (draft.length) {
      const total = draft.reduce((n, f) => n + bytes(f.data), 0);
      list.append(
        el(
          "small",
          `${draft.length}/4 · ${(total / 1000).toFixed(1)} KB / 16 MB · 4 MB per image, 100 KB per text file`,
        ),
      );
    }
  }
  async function validate() {
    const { draft, sid } = get();
    for (const file of draft) {
      const source = sources.get(file);
      if (source && !file.changed) {
        try {
          await source.slice(0, 1).arrayBuffer();
        } catch {
          file.changed = true;
          draw();
        }
      }
      if (file.changed)
        throw Error("A file changed. Reattach it or keep the saved copy.");
      if (file.type === "text/plain" && bytes(file.data) > textLimit)
        throw Error("Edit the page range to fit within 100 KB.");
    }
    if ([...failed.values()].some((f) => f.sid === sid))
      throw Error("Retry or dismiss failed attachments first.");
  }
  window.addEventListener("focus", () => void validate().catch(() => {}));
  return { add, draw, validate };
}
