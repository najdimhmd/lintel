export function promptEditor({ input, form, tools, el, workspace, prefs }) {
  let undo,
    composing = false;
  const controls =
    /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]/g;
  const paths = /@`([^`\n]+)`/g;
  function button(label, fn) {
    const b = el("button", label);
    b.type = "button";
    b.onclick = fn;
    tools.append(b);
  }
  function replace(
    text,
    start = input.selectionStart,
    end = input.selectionEnd,
    original,
  ) {
    const before = input.value;
    input.setRangeText(text, start, end, "end");
    undo = {
      before:
        original === undefined
          ? before
          : before.slice(0, start) + original + before.slice(end),
      start,
      end: original === undefined ? end : start + original.length,
      after: input.value,
    };
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus({ preventScroll: true });
  }
  function revert() {
    if (!undo || undo.after !== input.value) return;
    const { before, start, end } = undo;
    undo = null;
    input.value = before;
    input.setSelectionRange(start, end);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
  }
  function fence() {
    const start = input.selectionStart;
    const selection = input.value.slice(start, input.selectionEnd);
    const ticks = "`".repeat(
      (selection.match(/`+/g) || []).reduce(
        (n, s) => Math.max(n, s.length + 1),
        3,
      ),
    );
    const prefix =
      (start && input.value[start - 1] !== "\n" ? "\n" : "") + ticks + "\n";
    replace(prefix + selection + "\n" + ticks + "\n");
    input.setSelectionRange(
      start + prefix.length,
      start + prefix.length + selection.length,
    );
  }
  function toggle() {
    form.classList.toggle("writing");
    draw();
    input.focus({ preventScroll: true });
  }
  function sendMode() {
    prefs.enter = !prefs.enter;
    window.Lintel.save("enter");
    draw();
    input.focus();
  }
  function draw() {
    tools.replaceChildren();
    if (undo?.after !== input.value) undo = null;
    if (undo) button("Undo formatting", revert);
    for (const match of input.value.matchAll(paths)) {
      button(`${match[1]} ×`, () =>
        replace("", match.index, match.index + match[0].length),
      );
    }
    if (controls.test(input.value)) {
      controls.lastIndex = 0;
      button("Reveal invisible characters", () =>
        replace(
          input.value.replace(
            controls,
            (code) =>
              `[U+${code.charCodeAt(0).toString(16).toUpperCase().padStart(4, "0")}]`,
          ),
          0,
          input.value.length,
        ),
      );
    }
    controls.lastIndex = 0;
    if (form.classList.contains("writing")) {
      button("Code block", fence);
      button(prefs.enter ? "Enter sends" : "Ctrl/⌘+Enter sends", sendMode);
      button("Exit writing mode", toggle);
    }
  }
  input.addEventListener("compositionstart", () => {
    composing = true;
  });
  input.addEventListener("compositionend", () => {
    composing = false;
  });
  input.addEventListener("keydown", (e) => {
    if (composing || e.isComposing || e.keyCode === 229) return;
    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key.toLowerCase() === "z" && !e.shiftKey && undo) {
      e.preventDefault();
      revert();
      return;
    }
    if (mod && e.shiftKey && e.key.toLowerCase() === "c") {
      e.preventDefault();
      fence();
      return;
    }
    if (e.key === "Escape" && form.classList.contains("writing")) {
      e.preventDefault();
      toggle();
      return;
    }
    if (e.key !== "Tab" || mod || e.altKey) return;
    const tokens = [
      ...input.value.matchAll(/\{\{[^{}\n]+\}\}|\$\{[^{}\n]+\}/g),
    ];
    const match = e.shiftKey
      ? tokens.reverse().find((t) => t.index < input.selectionStart)
      : tokens.find((t) => t.index >= input.selectionEnd);
    if (match) {
      e.preventDefault();
      input.setSelectionRange(match.index, match.index + match[0].length);
    }
  });
  input.addEventListener("paste", (event) => {
    if (event.clipboardData.files.length || composing) return;
    const text = event.clipboardData
      .getData("text/plain")
      .replace(/\r\n?/g, "\n");
    if (!text) return;
    const root = workspace()?.replace(/\/+$/, "");
    const relative =
      root && text.startsWith(root + "/") ? text.slice(root.length + 1) : text;
    const safe = !/[`\n]/.test(relative) && !relative.split("/").includes("..");
    const isPath =
      safe &&
      (text !== relative || /^(?:\.\/)?[\w.-]+(?:\/[\w.-]+)+\.\w+$/.test(text));
    if (isPath) {
      event.preventDefault();
      replace(
        "@`" + relative + "`",
        input.selectionStart,
        input.selectionEnd,
        text,
      );
    } else if (text.includes("\n") || text.search(controls) >= 0) {
      event.preventDefault();
      const line = input.value.slice(0, input.selectionStart).split("\n").pop();
      const indent = /^[ \t]+$/.test(line) ? line : "";
      const formatted = text.replace(/\n(?=.)/g, "\n" + indent);
      if (indent)
        replace(formatted, input.selectionStart, input.selectionEnd, text);
      else {
        input.setRangeText(
          text,
          input.selectionStart,
          input.selectionEnd,
          "end",
        );
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    }
  });
  return {
    draw,
    composing: () => composing,
    commands: () => [
      ["fence", "Wrap selection in code block", fence],
      [
        "writing",
        form.classList.contains("writing")
          ? "Exit writing mode"
          : "Expand writing mode",
        toggle,
      ],
      [
        "send-mode",
        prefs.enter ? "Require Ctrl/⌘+Enter to send" : "Use Enter to send",
        sendMode,
      ],
    ],
  };
}
