// The AI workspace page's script (conversations, asking, tables and charts with downloads).
// It expects the AI workspace markup (.aiwrap: history list, log, composer) and these endpoints: GET /api/ai/chats,
// GET|PATCH|DELETE /api/ai/chats/{id}, POST /api/ai/ask (one JSON event a line), GET /api/ai/messages/{id}/{n}.csv|xlsx,
// and POST /api/ai/actions {message, index, decision: confirm|cancel} for changes the assistant proposes.
// Blocks: text, note, table, chart, facts (a card of figures), action (a change awaiting Confirm), draft (a message the
// reader sends himself), link. ?q= asks on arrival from this site and only fills the box from elsewhere; ?chat= opens one.
// Voice: a #mic button (hidden until the browser can listen) asks by voice in T.lang; an answer's message.speech is read
// aloud after a spoken question, and every answer has a Listen button. Words: ai_ph, ai_listening, ai_listen, ai_mic_*.
// __WORDS__ is the page's texts as JSON, __ICONS__ the pencil, trash, download, copy and search icons as SVG strings.
(function () {
  const T = __WORDS__, EYE = __ICONS__;
  const $ = id => document.getElementById(id);
  const log = $("log"), welcome = $("welcome"), form = $("ask"), box = $("q"), send = $("send"), left = $("ai-left");
  const lists = [$("chats"), $("chats-m")], titleEl = $("ai-title");
  let current = null, chats = [], busy = null, filter = "";
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition, mic = $("mic"), talk = window.speechSynthesis || null;
  let rec = null;
  // a link a model or an API names: this site's own path or a web address, never a script
  function safeHref(href) {
    if (typeof href !== "string") return false;
    try { const u = new URL(href, location.origin); return u.protocol === "https:" || u.protocol === "http:"; } catch (e) { return false; }
  }
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function icon(name, cls) {
    const s = el("span", cls || "");
    s.innerHTML = EYE[name];
    return s.firstChild;
  }
  async function api(path, opts) {
    const r = await fetch(path, Object.assign({headers: {"Content-Type": "application/json"}}, opts || {}));
    if (!r.ok) throw new Error(String(r.status));
    return r.json();
  }
  function bottom() { log.scrollTop = log.scrollHeight; }
  function setLeft(n) { left.textContent = n === null || n === undefined ? "" : T.ai_left.replace("{n}", n); }

  // ----- conversations
  function group(iso) {
    const d = new Date(iso), now = new Date(), day = 86400000;
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (d.getTime() >= start) return T.ai_today;
    if (d.getTime() >= start - day) return T.ai_yesterday;
    return d.getTime() >= start - 6 * day ? T.ai_week : T.ai_earlier;
  }
  function drawChats() {
    const shown = chats.filter(c => !filter || c.title.toLowerCase().includes(filter));
    for (const list of lists) {
      list.replaceChildren();
      let last = "";
      for (const c of shown) {
        const g = group(c.updated_at);
        if (g !== last) { list.append(el("p", "eyebrow", g)); last = g; }
        const row = el("div", "chat"), open = el("button");
        open.append(el("bdi", "", c.title));  // the title keeps its own direction, the row keeps the page's
        if (c.id === current) row.setAttribute("aria-current", "true");
        open.type = "button"; open.title = c.title;
        open.addEventListener("click", () => { openChat(c.id); const m = $("m-chats"); if (m.open) m.close(); });
        const ren = el("button", "mini"), del = el("button", "mini");
        ren.type = del.type = "button";
        ren.setAttribute("aria-label", T.ai_rename); del.setAttribute("aria-label", T.ai_delete);
        ren.append(icon("pencil")); del.append(icon("trash"));
        ren.addEventListener("click", () => { $("rename-id").value = c.id; $("rename-title").value = c.title; $("m-chats").close(); $("m-rename").showModal(); });
        del.addEventListener("click", () => { $("delete-id").value = c.id; $("m-chats").close(); $("m-delete").showModal(); });
        row.append(open, ren, del);
        list.append(row);
      }
      list.nextElementSibling.hidden = shown.length > 0;
    }
  }
  async function loadChats() {
    try { const got = await api("/api/ai/chats"); chats = got.chats; setLeft(got.left); drawChats(); } catch (e) { /* the list stays as it was */ }
  }
  function fresh() {
    current = null;
    titleEl.textContent = T.ai_new;
    log.replaceChildren(welcome);
    welcome.hidden = false;
    drawChats();
    box.focus();
  }
  async function openChat(id) {
    let got;
    try { got = await api("/api/ai/chats/" + id); } catch (e) { return; }
    current = id;
    titleEl.textContent = got.title;
    welcome.hidden = true;
    log.replaceChildren();
    for (const m of got.messages) log.append(m.role === "user" ? mine(m.blocks[0].text) : theirs(m));
    drawChats();
    bottom();
  }

  // ----- drawing an answer
  function mine(text) { return el("div", "msg me", text); }
  function links(mid, n) {
    const span = el("span", "dl");
    for (const [ext, label] of [["csv", T.ai_csv], ["xlsx", T.ai_xlsx]]) {
      const a = el("a", "rowact", label);
      a.href = "/api/ai/messages/" + mid + "/" + n + "." + ext;
      a.setAttribute("download", "");
      a.prepend(icon("download"));
      span.append(a);
    }
    return span;
  }
  function tableEl(block, per, plain) {
    const wrap = el("div", "dt");
    wrap.dataset.table = ""; wrap.dataset.per = per;
    const tools = el("div", "toolbar"), search = el("label", "search"), input = el("input");
    input.type = "search"; input.dataset.search = ""; input.placeholder = T.search; input.setAttribute("aria-label", T.search);
    search.append(icon("search"), input);
    const end = el("span", "end"), count = el("span", "count");
    count.dataset.count = "";
    end.append(count);
    tools.append(search, end);
    const scroll = el("div", "scroll"), table = el("table", "grid"), head = el("tr"), body = el("tbody");
    const code = block.columns.findIndex(c => c.key === "code");
    const nums = block.columns.map((c, i) => c.kind === "num" ? i : -1).filter(i => i >= 0).slice(0, 2);
    const keep = block.keep || [];
    const cls = i => i === 0 ? "main" : (block.columns[i].kind === "num" ? "num" : "") + (nums.includes(i) || keep.includes(block.columns[i].key) ? "" : " sm-hide");
    block.columns.forEach((c, i) => {
      if (i === code) return;
      const th = el("th", cls(i), c.label);
      th.scope = "col"; th.dataset.sort = "";
      head.append(th);
    });
    for (const r of block.rows) {
      const tr = el("tr");
      r.forEach((cell, i) => {
        if (i === code) return;
        const td = el("td", cls(i));
        if (i === 0) { td.append(el("b", "", cell[1])); if (code > 0) td.append(el("small", "", r[code][1])); }
        else td.textContent = cell[1];
        td.dataset.v = cell[0] === null ? "" : cell[0];
        tr.append(td);
      });
      body.append(tr);
    }
    const thead = el("thead"); thead.append(head);
    table.append(thead, body); scroll.append(table);
    const none = el("p", "empty", T.no_match); none.dataset.none = ""; none.hidden = true;
    const pager = el("nav", "pager"); pager.dataset.pager = "";
    if (!plain) wrap.append(tools);
    wrap.append(scroll, none, pager);
    return wrap;
  }
  function tsv(block) {
    return [block.columns.map(c => c.label).join("\t")].concat(block.rows.map(r => r.map(c => c[0] === null ? "" : c[0]).join("\t"))).join("\n");
  }
  function chartEl(block) {
    const chart = el("div", "chart"), grid = el("div", "grid"), cols = el("div", "cols");
    block.ticks.forEach((t, i) => {
      const tick = el("div", "tick" + (i === 0 ? " base" : ""));
      tick.style.bottom = (i * 25) + "%";
      tick.append(el("span", "", t));
      grid.append(tick);
    });
    const n = block.values.length, every = Math.max(1, Math.ceil(n / 6));
    block.values.forEach((v, i) => {
      const col = el("div", "colm"), tip = el("div", "tip"), bar = el("div", "bar"), x = el("div", "x");
      if (i % every === 0) x.append(el("span", "", block.labels[i]));
      col.tabIndex = 0; col.setAttribute("role", "img"); col.setAttribute("aria-label", block.labels[i] + ": " + block.display[i]);
      tip.append(el("b", "", block.display[i]), document.createTextNode(block.labels[i]));
      bar.style.height = "calc((100% - 34px) * " + (block.top ? v / block.top : 0).toFixed(4) + ")";
      if (block.kind === "line") bar.classList.add("dotbar");
      col.append(tip, bar, x);
      cols.append(col);
    });
    chart.append(grid, cols);
    if (block.kind === "line" && n > 1) {
      const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), line = document.createElementNS(ns, "polyline");
      svg.setAttribute("viewBox", "0 0 100 100"); svg.setAttribute("preserveAspectRatio", "none"); svg.setAttribute("class", "line");
      const rtl = document.documentElement.dir === "rtl";
      line.setAttribute("points", block.values.map((v, i) => {
        const at = (i + 0.5) / n * 100;
        return (rtl ? 100 - at : at).toFixed(2) + "," + (100 - (block.top ? v / block.top : 0) * 100).toFixed(2);
      }).join(" "));
      svg.append(line);
      grid.append(svg);
    }
    return chart;
  }
  // a signed or percent figure inside right-to-left text keeps its own left-to-right order
  function words(text) {
    const frag = document.createDocumentFragment(), re = /[-−]\d[\d,.]*%?|\d[\d,.]*%/g;
    let at = 0, m;
    while ((m = re.exec(text))) {
      const b = el("bdi", "", m[0]);
      b.dir = "ltr";
      frag.append(document.createTextNode(text.slice(at, m.index)), b);
      at = m.index + m[0].length;
    }
    frag.append(document.createTextNode(text.slice(at)));
    return frag;
  }
  function kv(rows) {
    const dl = el("dl", "kv");
    for (const r of rows || []) {
      const d = el("div"), dt = el("dt"), dd = el("dd"), v = el("bdi", "", r.v);
      if (r.fig) v.dir = "ltr";
      if (r.pill) { const p = el("span", "pill " + r.pill); p.append(v); dd.append(p); } else dd.append(v);
      if (r.small) { const sm = el("small"); sm.append(words(r.small)); dd.append(sm); }
      dt.append(words(r.k));
      d.append(dt, dd);
      dl.append(d);
    }
    return dl;
  }
  // the model's text: paragraphs, "- " lines as a list, **words** in bold; built as text, never as markup
  function inline(text) {
    const frag = document.createDocumentFragment();
    String(text).split(/(\*\*[^*]+\*\*)/).forEach(part => {
      if (/^\*\*[^*]+\*\*$/.test(part)) frag.append(el("strong", "", part.slice(2, -2)));
      else if (part) frag.append(document.createTextNode(part.replace(/^#+\s*/, "")));
    });
    return frag;
  }
  function prose(text) {
    const frag = document.createDocumentFragment();
    for (const para of String(text).split(/\n\s*\n/)) {
      const lines = para.trim().split("\n").map(l => l.trim()).filter(Boolean);
      if (!lines.length) continue;
      const items = lines.filter(l => /^[-•*]\s+/.test(l));
      if (items.length && items.length === lines.length) {
        const ul = el("ul");
        items.forEach(l => { const li = el("li"); li.append(inline(l.replace(/^[-•*]\s+/, ""))); ul.append(li); });
        frag.append(ul);
      } else {
        const p = el("p");
        lines.forEach((l, i) => { if (i) p.append(el("br")); p.append(inline(l)); });
        frag.append(p);
      }
    }
    return frag;
  }
  // a card of figures the server worked out: an optional verdict, one figure a row, what it leaves out
  function factsEl(block) {
    const card = el("section", "ai-block calc"), head = el("header");
    head.append(el("h3", "", block.title));
    card.append(head);
    if (block.verdict || block.lead) {
      const v = el("p", "verdict"), lead = el("span");
      lead.append(words(block.lead || ""));
      if (block.verdict) v.append(el("span", "pill " + block.verdict_kind, block.verdict_text));
      v.append(lead);
      card.append(v);
    }
    if (block.rows && block.rows.length) card.append(kv(block.rows));
    if (block.note) card.append(el("p", "src", block.note));
    return card;
  }
  // a change the assistant proposes: nothing happens until the reader confirms it here, and it runs once
  function actionEl(block, mid, n) {
    const card = el("section", "ai-block calc action"), head = el("header"), foot = el("div", "acts");
    head.append(el("h3", "", block.title));
    card.append(head);
    if (block.lead) card.append(el("p", "verdict", block.lead));
    card.append(kv(block.rows));
    if (block.status === "pending") {
      const yes = el("button", "btn", T.ac_confirm), no = el("button", "btn ghost", T.ac_cancel);
      yes.type = no.type = "button";
      const decide = async decision => {
        yes.disabled = no.disabled = true;
        try {
          const got = await api("/api/ai/actions?lang=" + T.lang, {method: "POST", body: JSON.stringify({message: mid, index: n, decision: decision})});
          card.replaceWith(actionEl(got.block, mid, n));
        } catch (e) {
          yes.disabled = no.disabled = false;
          foot.append(el("p", "banner bad", T.ac_e_net));
        }
      };
      yes.addEventListener("click", () => decide("confirm"));
      no.addEventListener("click", () => decide("cancel"));
      foot.append(el("span", "pill warn", T.ac_pending), yes, no);
    } else if (block.status === "done") {
      foot.append(el("span", "pill ok", T.ac_done), el("span", "", block.result || ""));
    } else if (block.status === "cancelled") {
      foot.append(el("span", "pill info", T.ac_cancelled));
    } else {
      foot.append(el("p", "banner bad", block.result || T.ac_e_net));
    }
    card.append(foot);
    return card;
  }
  // a message drafted for the reader: he edits it, copies it or opens it in WhatsApp, and sends it himself
  function draftEl(block) {
    const card = el("section", "ai-block calc draft"), head = el("header"), text = el("textarea");
    head.append(el("h3", "", block.title));
    text.value = block.text; text.dir = "auto"; text.rows = Math.min(14, block.text.split("\n").length + 2);
    text.setAttribute("aria-label", block.title);
    const foot = el("div", "acts"), copy = el("button", "btn", T.dr_copy), wa = el("a", "btn ghost", T.dr_whatsapp);
    copy.type = "button";
    copy.prepend(icon("copy"));
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(text.value); copy.lastChild.textContent = T.dr_copied; } catch (e) { text.select(); }
    });
    wa.target = "_blank"; wa.rel = "noopener";
    const link = () => { wa.href = "https://wa.me/" + (block.phone || "") + "?text=" + encodeURIComponent(text.value); };
    link();
    text.addEventListener("input", link);
    foot.append(copy, wa);
    card.append(head, text, foot, el("p", "src", T.dr_note));
    return card;
  }
  function blockEl(block, mid, n) {
    if (block.type === "text") return prose(block.text);
    if (block.type === "note") return el("p", "banner", block.text);
    if (block.type === "facts" || block.type === "calc") return factsEl(block);
    if (block.type === "action") return actionEl(block, mid, n);
    if (block.type === "draft") return draftEl(block);
    if (block.type === "link") { const a = el("a", "btn ghost", block.text); if (safeHref(block.href)) a.href = block.href; return a; }
    const card = el("section", "ai-block"), head = el("header"), h = el("h3", "", block.title);
    head.append(h);
    if (block.type === "table") {
      const copy = el("button", "rowact", T.ai_copy);
      copy.type = "button"; copy.prepend(icon("copy"));
      copy.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(tsv(block)); copy.lastChild.textContent = T.ai_copied; } catch (e) { /* no clipboard here */ }
      });
      head.append(copy, links(mid, n));
      card.append(head, tableEl(block, 8, block.rows.length <= 6));
    } else {
      const flip = el("button", "rowact", T.ai_as_table), chart = chartEl(block), table = tableEl(block, 100, true);
      flip.type = "button"; table.hidden = true;
      flip.addEventListener("click", () => {
        table.hidden = !table.hidden; chart.hidden = !table.hidden;
        flip.textContent = table.hidden ? T.ai_as_table : T.ai_as_chart;
      });
      head.append(flip, links(mid, n));
      card.append(head, chart, table);
    }
    return card;
  }
  function theirs(m, more) {
    const wrap = el("div", "msg ai");
    m.blocks.forEach((b, n) => wrap.append(blockEl(b, m.id, n)));
    if (talk && m.speech) {
      const play = el("button", "rowact say", T.ai_listen);
      play.type = "button"; play.prepend(icon("speaker"));
      play.addEventListener("click", () => { if (play.classList.contains("on")) hush(); else say(m.speech, play); });
      wrap.append(play);
      wrap._say = play;
    }
    wrap.querySelectorAll("[data-table]").forEach(t => window.kitTable(t));
    if (m.checked && m.checked.length) {
      const d = el("details", "checked"), ul = el("ul");
      d.append(el("summary", "", T.ai_checked));
      m.checked.forEach(c => ul.append(el("li", "", c)));
      d.append(ul);
      wrap.append(d);
    }
    if (more && more.length) {
      const next = el("div", "next"), chips = el("div", "chips");
      next.append(el("p", "eyebrow", T.ai_next));
      more.forEach(q => { const c = el("button", "chip", q); c.type = "button"; c.dataset.q = q; chips.append(c); });
      next.append(chips);
      wrap.append(next);
    }
    return wrap;
  }

  // ----- asking
  function working() {
    const w = el("div", "msg ai work"), dot = el("span", "pulse"), text = el("span", "", T.ai_thinking), stop = el("button", "rowact", T.ai_stop);
    stop.type = "button";
    stop.addEventListener("click", () => { if (busy) busy.abort(); });
    w.append(dot, text, stop);
    return w;
  }
  function failed(text, question) {
    const w = el("div", "msg ai"), p = el("p", "banner bad", text), again = el("button", "btn ghost", T.ai_retry);
    again.type = "button";
    again.addEventListener("click", () => { w.remove(); ask(question); });
    w.append(p, again);
    return w;
  }
  async function ask(question, byVoice) {
    question = (question || "").trim();
    if (!question || busy) return;
    hush();
    document.querySelectorAll(".next").forEach(n => n.remove());
    welcome.hidden = true;
    const q = mine(question), w = working();
    log.append(q, w);
    box.value = ""; grow(); bottom();
    busy = new AbortController();
    send.disabled = true;
    let done = false;
    const fail = text => { w.remove(); q.remove(); log.append(failed(text, question)); if (!log.querySelector(".msg.me")) { /* keep the retry in view */ } bottom(); };
    try {
      const r = await fetch("/api/ai/ask?lang=" + T.lang, {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({chat: current, text: question}), signal: busy.signal});
      if (!r.ok || !r.body) throw new Error(String(r.status));
      const reader = r.body.getReader(), decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const {value, done: end} = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), {stream: !end});
        let at;
        while ((at = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, at).trim();
          buffer = buffer.slice(at + 1);
          if (!line) continue;
          const ev = JSON.parse(line);
          if (ev.type === "activity") w.children[1].textContent = ev.text;
          else if (ev.type === "error") { done = true; fail(ev.text); }
          else if (ev.type === "answer") {
            done = true;
            w.remove();
            const reply = theirs(ev.message, ev.more);
            log.append(reply);
            if (byVoice && reply._say) say(ev.message.speech, reply._say);
            if (ev.chat.title) titleEl.textContent = ev.chat.title;
            current = ev.chat.id;
            setLeft(ev.left);
            loadChats();
            bottom();
          }
        }
        if (end) break;
      }
      if (!done) fail(T.ai_e_net);
    } catch (e) {
      if (e.name === "AbortError") { w.remove(); q.remove(); box.value = question; grow(); if (!log.querySelector(".msg")) welcome.hidden = false; }
      else if (!done) fail(T.ai_e_net);
    }
    busy = null;
    send.disabled = false;
  }
  function grow() { box.style.height = "auto"; box.style.height = Math.min(160, box.scrollHeight) + "px"; }

  // ----- voice, both ways, with the phone's own speech
  function voice() {
    const all = talk.getVoices(), want = T.lang === "ar" ? "ar-SA" : "en-US";
    return all.find(v => v.lang === want) || all.find(v => (v.lang || "").toLowerCase().startsWith(T.lang)) || null;
  }
  function hush() {
    if (talk) talk.cancel();
    document.querySelectorAll(".say.on").forEach(b => b.classList.remove("on"));
  }
  function say(text, button) {
    if (!talk || !text) return;
    hush();
    const parts = text.match(/[^.!?؟\n]+[.!?؟]*/g) || [text];  // short pieces: some browsers stop a long one halfway
    const v = voice();
    parts.forEach((p, i) => {
      const u = new SpeechSynthesisUtterance(p.trim());
      u.lang = T.lang === "ar" ? "ar-SA" : "en-US";
      if (v) u.voice = v;
      if (i === parts.length - 1 && button) u.onend = () => button.classList.remove("on");
      talk.speak(u);
    });
    if (button) button.classList.add("on");
  }
  function hint(text) {
    box.placeholder = text;
    setTimeout(() => { box.placeholder = T.ai_ph; }, 4000);
  }
  if (Rec && mic) {
    mic.hidden = false;
    mic.addEventListener("click", () => {
      if (rec) { rec.stop(); return; }
      hush();
      if (talk) talk.speak(new SpeechSynthesisUtterance(""));  // a phone only speaks later if a tap started it
      rec = new Rec();
      rec.lang = T.lang === "ar" ? "ar-SA" : "en-US";
      rec.interimResults = true; rec.continuous = false; rec.maxAlternatives = 1;
      let heard = "";
      rec.onresult = e => { heard = Array.from(e.results).map(r => r[0].transcript).join(" "); box.value = heard; grow(); };
      rec.onerror = e => {
        if (e.error === "not-allowed" || e.error === "service-not-allowed") hint(T.ai_mic_denied);
        else if (e.error === "no-speech") hint(T.ai_mic_none);
      };
      rec.onend = () => {
        rec = null;
        mic.classList.remove("on");
        mic.setAttribute("aria-pressed", "false");
        if (box.placeholder === T.ai_listening) box.placeholder = T.ai_ph;
        if (heard.trim()) ask(heard, true);
      };
      box.value = ""; grow();
      box.placeholder = T.ai_listening;
      mic.classList.add("on");
      mic.setAttribute("aria-pressed", "true");
      try { rec.start(); } catch (err) { rec = null; mic.classList.remove("on"); box.placeholder = T.ai_ph; }
    });
  }
  form.addEventListener("submit", e => { e.preventDefault(); ask(box.value); });
  box.addEventListener("input", grow);
  box.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); ask(box.value); } });
  document.addEventListener("click", e => {
    const chip = e.target.closest("[data-q]");
    if (chip) ask(chip.dataset.q);
    if (e.target.closest("[data-new]")) { const m = $("m-chats"); if (m.open) m.close(); fresh(); }
  });
  document.querySelectorAll("[data-chat-search]").forEach(i => i.addEventListener("input", () => { filter = i.value.trim().toLowerCase(); drawChats(); }));
  $("rename-form").addEventListener("submit", async e => {
    e.preventDefault();
    const id = Number($("rename-id").value), title = $("rename-title").value.trim();
    if (!title) return;
    try { await api("/api/ai/chats/" + id, {method: "PATCH", body: JSON.stringify({title: title})}); } catch (err) { return; }
    if (id === current) titleEl.textContent = title;
    $("m-rename").close();
    loadChats();
  });
  $("delete-go").addEventListener("click", async () => {
    const id = Number($("delete-id").value);
    try { await api("/api/ai/chats/" + id, {method: "DELETE"}); } catch (err) { return; }
    $("m-delete").close();
    if (id === current) fresh();
    loadChats();
  });
  loadChats();
  // a link can ask a question or open a chat; one from another site only fills the box
  const params = new URLSearchParams(location.search), wanted = (params.get("q") || "").trim().slice(0, 2000);
  const opened = Number(params.get("chat")) || 0;
  if (wanted || opened) history.replaceState(null, "", location.pathname);
  if (opened) openChat(opened);
  else if (wanted && T.here) ask(wanted);  // T.here: the server saw Sec-Fetch-Site: same-origin
  else if (wanted) { box.value = wanted; grow(); }
})();
