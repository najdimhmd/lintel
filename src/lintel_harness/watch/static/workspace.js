(function () {
  "use strict";
  const $ = id => document.getElementById(id);
  const el = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = text; if (cls) n.className = cls; return n; };
  const params = new URLSearchParams(location.search);
  const logs = location.pathname === "/logs";
  let projectId = logs ? params.get("project") : null, projectGeneration = "", polling = false;
  let sid = params.get("session"), state, token, sessions = [], projects = [], skills = [], draft = [], requestId, stream;
  let runKey, offset = 0, events = [], identities = new Set(), active = new Map(), phase = "idle";
  let visible = 150, follow = true, busy = false, version = "", selectedView = "workspace", attached = 0;
  let projectsUpdated = 0, sidebarVersion = "";
  let streamEpoch = 0, lastActivity = Date.now(), lastPlace = "board", options;
  const defaults = {provider: "claude-code", model: "claude-opus-5-5", approval: "deny", mode: "task", budget: null, skills: [], plan: "", base_url: ""};
  try { options = {...defaults, ...JSON.parse(localStorage.getItem("lintel.workspace.options") || "{}")}; } catch (_) { options = {...defaults}; }
  const uid = () => crypto.randomUUID().replaceAll("-", "");
  function notice(text) { $("notice").hidden = !text; $("notice").textContent = text || ""; }
  function connected(ok, text) { $("connection").dataset.connected = String(ok); $("connection").textContent = text; }
  async function api(path, body) {
    const result = await fetch(path, body === undefined ? {cache: "no-store"} : {method: "POST", headers: {"Content-Type": "application/json", "X-Watch-Token": token}, body: JSON.stringify(body)});
    const value = await result.json();
    if (!result.ok) throw new Error(value.error || "Request failed (" + result.status + ")");
    return value;
  }
  const route = suffix => "/api/workspace/" + sid + (suffix || "");
  function handle(fn) { return async event => { try { await fn(event); } catch (error) { notice(error.message); } }; }
  async function copy(text) { await navigator.clipboard.writeText(text); notice("Copied to clipboard."); }
  const db = new Promise((resolve, reject) => {
    const opening = indexedDB.open("lintel-workspace", 1);
    opening.onupgradeneeded = () => opening.result.createObjectStore("drafts");
    opening.onsuccess = () => resolve(opening.result);
    opening.onerror = () => reject(opening.error);
  });
  db.catch(() => notice("Browser draft storage is unavailable; keep a copy before leaving."));
  async function draftStore(value, key = sid || "new") {
    const database = await db;
    return new Promise((resolve, reject) => {
      const transaction = database.transaction("drafts", value === undefined ? "readonly" : "readwrite");
      const table = transaction.objectStore("drafts");
      const request = value === undefined ? table.get(key) : table.put(value, key);
      transaction.oncomplete = () => resolve(request.result);
      transaction.onerror = () => reject(transaction.error);
    });
  }
  async function saveDraft() { await draftStore({text: $("prompt").value, attachments: draft, requestId}); }
  async function restoreDraft() {
    try { const value = await draftStore(); $("prompt").value = value?.text || ""; draft = value?.attachments || []; requestId = value?.requestId || uid(); }
    catch (_) { draft = []; requestId = uid(); }
    drawAttachments();
  }
  function drawAttachments() {
    $("attachment-list").replaceChildren();
    draft.forEach((file, index) => {
      const box = el("div", null, "attachment");
      if (file.type.startsWith("image/")) { const image = el("img"); image.src = "data:" + file.type + ";base64," + file.data; image.alt = file.name; box.append(image); }
      const remove = el("button", "×"); remove.type = "button"; remove.setAttribute("aria-label", "Remove " + file.name);
      remove.onclick = handle(async () => { draft.splice(index, 1); requestId = uid(); drawAttachments(); await saveDraft(); });
      box.append(el("span", file.name), remove); $("attachment-list").append(box);
    });
  }
  async function addFiles(files) {
    attached++;
    try {
      for (const file of files) {
        if (draft.length >= 4) throw new Error("Attach at most four files per message.");
        const image = /image\/(png|jpeg|webp|gif)$/.test(file.type);
        if ((!image && !/\.(txt|md|json|csv|log|py|js|ts|toml|ya?ml)$/i.test(file.name)) || file.size > (image ? 4000000 : 100000)) throw new Error("Use PNG, JPEG, GIF or WebP under 4 MB, or a UTF-8 text file under 100 KB.");
        const data = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result.split(",")[1]); reader.onerror = () => reject(reader.error); reader.readAsDataURL(file); });
        draft.push({name: file.name, type: image ? file.type : "text/plain", data}); requestId = uid();
      }
    } finally { attached--; drawAttachments(); await saveDraft(); }
  }
  function sidebar() {
    const signature = JSON.stringify([sid, sessions.map(item => [item.id, item.title, item.status, item.workspace]), projects.map(item => [item.id, item.name, item.status, item.passed, item.milestones])]);
    if (signature === sidebarVersion) return;
    sidebarVersion = signature;
    $("sessions").replaceChildren(...sessions.map(item => {
      const button = el("button", item.title); button.setAttribute("aria-current", String(item.id === sid));
      button.append(el("small", item.status + " · " + item.workspace.split("/").filter(Boolean).pop()));
      button.onclick = handle(() => choose(item.id)); return button;
    }));
    if (!sessions.length) $("sessions").append(el("p", "No conversations yet", "empty-conversations"));
    $("project-shortcuts").replaceChildren(...projects.slice(0, 6).map(item => {
      const link = el("a"); link.href = "/p/" + encodeURIComponent(item.id);
      link.dataset.running = String(item.status === "running");
      link.title = "Build: " + item.name;
      link.append(el("span", HW.projectName(item)), el("small", item.status + " · " + item.passed + " / " + item.milestones + " milestones"));
      return link;
    }));
    if (!projects.length) $("project-shortcuts").append(el("p", "No project builds yet", "empty-conversations"));
  }
  async function refreshProjects() {
    projectsUpdated = Date.now();
    const value = await api("/api/projects");
    projects = (value.projects || []).slice().sort((a, b) => Number(b.status === "running") - Number(a.status === "running") || (b.updated || 0) - (a.updated || 0));
    sidebar();
  }
  async function choose(id) {
    if (projectId) { location.href = "/logs?session=" + id; return; }
    if (sid !== id) resetProjectOptions();
    await saveDraft().catch(() => {}); sid = id; state = null; version = ""; resetRun();
    history.replaceState(null, "", (logs ? "/logs" : "/workspace") + "?session=" + sid);
    await restoreDraft(); await refresh(); sidebar();
  }
  function renderSession(next) {
    state = next;
    $("title").textContent = next.title; $("workspace-path").textContent = next.workspace;
    document.querySelector('[data-nav="logs"]').href = "/logs?session=" + sid;
    document.querySelector('[data-nav="workspace"]').href = "/workspace?session=" + sid;
    $("logs-link").href = "/logs?session=" + sid; $("back-workspace").href = "/workspace?session=" + sid;
    $("stop").hidden = !["running", "queued", "stopping"].includes(next.status);
    $("send").textContent = $("stop").hidden ? "Send ↑" : "Queue ↑";
    $("run-status").textContent = next.status;
    if (next.error) notice(next.error);
    if (next.status === "interrupted" || next.status === "detached") notice("The server restarted during a run. An earlier process may still be working; inspect its console before starting another run.");
    if (next.queue.length && !["running", "queued", "stopping"].includes(next.status)) {
      notice("Queued messages are paused. Inspect the last run before resuming.");
      const resume = el("button", "Resume queue"); resume.onclick = handle(async () => { await api(route("/resume"), {}); notice(""); await refresh(); }); $("notice").append(" ", resume);
    }
    const signature = JSON.stringify(next.messages);
    if (signature !== version) {
      version = signature;
      const nearBottom = $("messages").scrollHeight - $("messages").scrollTop - $("messages").clientHeight < 100;
      $("messages").replaceChildren(...next.messages.map(message => {
        const box = el("article", null, "message " + message.role), meta = el("div", null, "message-meta");
        const button = el("button", "Copy"); button.onclick = handle(() => copy(message.text));
        meta.append(el("strong", message.role === "user" ? "You" : "Assistant"), el("span", message.status), button);
        box.append(meta, el("div", message.text, "message-text"));
        if (message.project_id) {
          const link = el("a", "Open milestone workshop ↗", "file");
          link.href = "/p/" + encodeURIComponent(message.project_id);
          box.append(link);
        }
        for (const file of message.attachments || []) {
          const link = el("a", file.name, "file"); link.href = route("/attachments/" + encodeURIComponent(file.file)); link.target = "_blank"; link.rel = "noopener";
          if (file.type.startsWith("image/")) { const image = el("img"); image.src = link.href; image.alt = file.name; link.prepend(image); } box.append(link);
        }
        return box;
      }));
      if (!next.messages.length) $("messages").append(el("div", "Describe what you want to build. Your agent will work in this folder.", "welcome"));
      if (nearBottom || next.messages.length < 3) $("messages").scrollTop = $("messages").scrollHeight;
      const old = $("log-run").value;
      $("log-run").replaceChildren(...next.messages.filter(m => m.role === "user").map(m => { const option = el("option", new Date(m.time * 1000).toLocaleTimeString() + " · " + m.text.slice(0, 65)); option.value = m.id; return option; }));
      $("log-run").value = old || next.current || next.messages.findLast(m => m.role === "user")?.id || "";
    }
    const userRuns = next.messages.filter(m => m.role === "user");
    const known = userRuns.filter(m => m.result?.cost_usd != null);
    const total = known.reduce((sum, m) => sum + m.result.cost_usd, 0);
    const missing = userRuns.some(m => !["queued", "running", "cancelled"].includes(m.status) && (!m.result || m.result.cost_complete === false || m.result.cost_usd == null));
    $("spend").textContent = known.length ? "$" + total.toFixed(4) + " recorded estimate" + (missing ? " · incomplete" : "") : "No recorded cost yet";
    $("spend").title = "API-equivalent estimate. Subscription cost is not an invoice. Running work may not be included yet.";
    if (document.activeElement !== $("preview-url")) $("preview-url").value = next.preview || "";
    if (next.preview && !$("preview-frame").getAttribute("src")) openPreview(next.preview);
    const key = logs ? $("log-run").value : next.current || userRuns.at(-1)?.id;
    if (key && key !== runKey) { resetRun(); runKey = key; startStream(); }
    if (!["running", "queued", "stopping"].includes(next.status)) active.clear();
    drawWorker();
  }
  async function refresh() {
    if (projectId) { await projectLogs(); return; }
    const id = sid;
    if (id) { const next = await api("/api/workspace/" + id); if (sid !== id) return; renderSession(next); }
    connected(true, "Connected · local");
  }
  function resetRun() {
    streamEpoch++; if (stream) stream.close(); stream = null; runKey = null; offset = 0; events = []; identities = new Set(); active.clear(); phase = "idle"; visible = 150;
    $("activity").replaceChildren(); $("full-log").replaceChildren(); $("project-link").hidden = true;
  }
  function startStream() {
    if (!sid || !runKey) return;
    const message = state.messages.find(m => m.id === runKey);
    if (message?.project_id) { projectView(message.project_id).catch(error => notice(error.message)); return; }
    const epoch = ++streamEpoch, key = runKey, sessionId = sid;
    $("log-download").hidden = false; $("log-download").href = route("/download/" + key);
    stream = new EventSource(route("/stream/" + key) + "?after=" + offset);
    function consume(event) {
      if (epoch !== streamEpoch) return;
      connected(true, "Connected · live events");
      const packet = JSON.parse(event.data); offset = packet.offset;
      for (const record of packet.events) {
        const identity = record.id;
        if (identity && identities.has(identity)) continue;
        if (identity) identities.add(identity);
        events.push(record); lastActivity = Date.now();
        if (record.type === "tool_start") { active.set(record.call_id, record); phase = "tool"; }
        if (record.type === "tool_result") active.delete(record.call_id);
        if (record.type === "model_start") phase = "thinking";
        if (record.type === "model_call") phase = "responding";
        if (record.type === "run_end") { phase = "done"; active.clear(); }
      }
      if (events.length > 10000) { events = events.slice(-10000); identities = new Set(events.map(e => e.id).filter(Boolean)); $("log-scope").textContent = "Showing the latest 10,000 events. Download includes the complete recorded log."; }
      drawEvents(); drawWorker();
      if (event.type === "finish") {
        stream.close(); stream = null; active.clear();
        api("/api/workspace/" + sessionId + "/console/" + key).then(value => { if (epoch === streamEpoch) $("console").textContent = value.text; }).catch(() => {});
        refresh().catch(() => {});
      }
    }
    stream.addEventListener("activity", consume); stream.addEventListener("finish", consume);
    stream.onerror = () => { if (epoch === streamEpoch) { connected(false, "Reconnecting · activity may be stale"); active.clear(); drawWorker(); } };
  }
  async function projectView(pid) {
    const project = await api("/api/projects/" + encodeURIComponent(pid));
    if (state?.messages.find(m => m.id === runKey)?.project_id !== pid) return;
    $("project-link").hidden = false; $("project-link").href = "/p/" + encodeURIComponent(pid);
    $("activity-title").textContent = project.passed + " / " + project.milestones + " milestones passed";
    $("activity-detail").textContent = "Project status: " + project.status + ". Open the milestone workshop for tests, review, and run logs.";
    $("log-download").hidden = true;
    $("full-log").replaceChildren(el("p", "This project has separate builder and reviewer runs."));
    const link = el("a", "Open project logs ↗"); link.href = "/logs?project=" + encodeURIComponent(pid); $("full-log").append(link);
    const agent = project.agents?.[0]; active.clear();
    if (agent?.strategy) {
      const focus = [agent.strategy, ...(agent.skills || [])].join(" · ");
      $("activity-detail").textContent = [agent.title, focus, ...(agent.checks || [])].filter(Boolean).join(" · ");
    }
    for (const call of agent?.active_calls || []) active.set(call.call_id || call.what, call);
    if (agent) moveWorker(agent.phase === "checking" ? "bench" : agent.doing?.place || "board", "think");
    $("activity").replaceChildren(...(project.stones || []).map(stone => el("div", (stone.title || stone.id) + " · " + (stone.stage || stone.status), "event")));
    $("parallel").textContent = active.size > 1 ? active.size + " concurrent tools" : "";
  }
  async function projectLogs() {
    const base = "/api/projects/" + encodeURIComponent(projectId);
    const project = await api(base);
    $("title").textContent = project.name + " · Logs"; $("workspace-path").textContent = project.workspace;
    $("back-workspace").href = "/p/" + encodeURIComponent(projectId); $("back-workspace").textContent = "Back to milestone workshop ↗";
    const runs = (project.stones || []).flatMap(stone => stone.runs.map(run => ({...run, title: stone.title || stone.id})));
    for (const agent of project.agents || []) if (!runs.some(r => r.stage === agent.stage && r.name === agent.name)) runs.push({...agent, kind: agent.role});
    const optionsKey = runs.map(r => r.stage + "/" + r.name).join("|");
    if (version !== optionsKey) {
      version = optionsKey; const old = $("log-run").value;
      $("log-run").replaceChildren(...runs.map(run => { const option = el("option", run.title + " · " + run.kind + " · " + run.name); option.value = run.stage + "/" + run.name; return option; }));
      $("log-run").value = runs.some(r => r.stage + "/" + r.name === old) ? old : runs.length ? runs.at(-1).stage + "/" + runs.at(-1).name : "";
    }
    const key = $("log-run").value;
    if (!key) { $("full-log").textContent = "No agent run has been recorded yet."; return; }
    if (key !== runKey) { resetRun(); runKey = key; projectGeneration = ""; }
    const encoded = key.split("/").map(encodeURIComponent).join("/");
    const packet = await api(base + "/events/" + encoded + "?after=" + offset + "&generation=" + encodeURIComponent(projectGeneration));
    if (runKey !== key) return;
    if (packet.reset) { events = []; identities.clear(); }
    offset = packet.offset; projectGeneration = packet.generation;
    for (const record of packet.events) { if (record.id && identities.has(record.id)) continue; if (record.id) identities.add(record.id); events.push(record); }
    if (events.length > 10000) { events = events.slice(-10000); identities = new Set(events.map(e => e.id).filter(Boolean)); $("log-scope").textContent = "Latest 10,000 events shown; download contains the complete log."; }
    $("log-download").href = base + "/download/" + encoded; $("log-download").hidden = false;
    $("console").textContent = "Builder and reviewer output is recorded in the selected run above. Done-check output is available in the milestone workshop.";
    drawEvents(); connected(true, "Connected · recorded events");
  }
  function station(record) {
    if (record.place) return record.place;
    const name = record.name || "", command = record.arguments?.command || record.arguments?.cmd || "";
    if (/plan/.test(name)) return "board";
    if (/write|edit|patch/.test(name)) return "desk";
    if (/browser|web|search_web|fetch/.test(name)) return "window";
    if (/bash|exec|shell/.test(name)) return /(^|[\s;&|])(pytest|jest|vitest|test|ruff|mypy|tsc)([\s;&|]|$)|npm (run )?test|cargo test|go test|python\S* -m pytest/.test(command) ? "bench" : "terminal";
    return "shelf";
  }
  function describe(record) {
    const args = record.arguments || {};
    return record.what || args.command || args.cmd || args.path || args.file_path || args.url || args.query || record.text || record.error || record.reason || record.stop_reason || record.name || record.type;
  }
  function moveWorker(place, mood) {
    lastPlace = place;
    const target = document.querySelector('.station[data-place="' + place + '"]');
    if (!target) return;
    const worker = $("worker"), x = target.offsetLeft + target.offsetWidth / 2 - 35, y = target.offsetTop + target.offsetHeight - 7;
    worker.style.transition = "transform .5s ease-in-out"; worker.style.transform = "translate(" + x + "px," + y + "px)";
    const buddy = worker.firstChild; if (buddy) { buddy.className = buddy.className.replace(/mood-\S+/g, ""); buddy.classList.add("mood-" + mood); }
    document.querySelectorAll(".station").forEach(button => button.classList.toggle("active", active.size > 0 && Array.from(active.values()).some(record => station(record) === button.dataset.place)));
  }
  function drawWorker() {
    if (state?.messages.find(m => m.id === runKey)?.project_id) return;
    const running = state && ["running", "queued", "stopping"].includes(state.status);
    const current = active.values().next().value;
    const place = current ? station(current) : "board";
    const moods = {desk: "write", shelf: "read", terminal: "type", bench: "type", window: "look", board: "think"};
    moveWorker(place, running && current ? moods[place] : running ? "think" : "sleep");
    $("parallel").textContent = active.size > 1 ? active.size + " concurrent tools" : "";
    $("activity-title").textContent = current ? ({bench: "Checking the work", desk: "Building", terminal: "At the terminal", shelf: "Exploring files", window: "Looking things up", board: "Planning"}[place]) : running ? (phase === "thinking" ? "Thinking through the next step" : "Waiting for the next event") : "Ready when you are";
    $("activity-detail").textContent = current ? String(describe(current)).slice(0, 220) : running ? "The agent has not reported an active tool. Last event " + Math.floor((Date.now() - lastActivity) / 1000) + "s ago." : "Movement follows recorded tool starts and finishes.";
  }
  function eventNode(record) {
    const node = el("details", null, "event" + (record.is_error || /error|failed/.test(record.type) ? " error" : ""));
    if (record.id) node.dataset.eventId = record.id;
    const summary = el("summary"), time = record.time ? new Date(record.time * 1000).toLocaleTimeString() : "+" + Number(record.t || 0).toFixed(1) + "s";
    summary.append(el("time", time), el("span", record.type.replaceAll("_", " "), "kind"), el("span", String(describe(record)).slice(0, 180), "description"));
    node.append(summary, el("pre", JSON.stringify(record, null, 2))); return node;
  }
  function filtered() { const query = $("log-filter").value.toLowerCase(); return events.filter(e => !query || JSON.stringify(e).toLowerCase().includes(query)); }
  function drawEvents() {
    const opened = new Set(Array.from(document.querySelectorAll("details.event[open]")).map(n => n.dataset.eventId).filter(Boolean));
    const latest = events.slice(-100);
    $("activity").replaceChildren(...latest.map(eventNode));
    if (follow) $("activity").scrollTop = $("activity").scrollHeight;
    if (logs) { const list = filtered(); $("full-log").replaceChildren(...list.slice(-visible).map(eventNode)); $("more-logs").hidden = list.length <= visible; $("more-logs").textContent = "Show earlier events (" + Math.max(0, list.length - visible) + ")"; }
    document.querySelectorAll("details.event").forEach(n => { n.open = opened.has(n.dataset.eventId); });
  }
  function openPreview(url) {
    $("preview-frame").src = url; $("preview-external").href = url;
    $("preview-status").textContent = "Preview requested · " + new URL(url).host;
  }
  async function changes() { if (!sid) return; $("changes-output").textContent = "Reading changes…"; $("changes-output").textContent = (await api(route("/changes"))).text; }
  function setView(name) {
    selectedView = name; for (const view of ["workspace", "preview", "changes"]) $(view === "workspace" ? "workshop-panel" : view + "-panel").hidden = view !== name;
    document.querySelectorAll("[data-view]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.view === name)));
    if (name === "changes") changes().catch(error => notice(error.message));
    if (name === "workspace") drawWorker();
  }
  function resetProjectOptions() {
    delete options.visual_review;
    delete options.clear_brief;
    delete options.review_rounds;
    delete options.learn_from;
  }
  $("mode").onchange = () => {
    $("project-controls").hidden = $("project-controls").disabled = $("mode").value !== "project";
  };
  function optionsForm() {
    for (const [id, key] of [["provider", "provider"], ["model", "model"], ["approval", "approval"], ["mode", "mode"], ["budget", "budget"], ["plan-file", "plan"], ["endpoint", "base_url"]]) $(id).value = options[key] ?? "";
    $("mode").onchange();
    $("learn-from").replaceChildren(new Option("Current project only", ""), ...projects.map(p => new Option(HW.projectName(p) + " · " + p.name, p.id)));
    $("learn-from").value = options.learn_from || "";
    $("review-rounds").value = options.review_rounds ?? 2;
    $("visual-review").checked = !!options.visual_review;
    $("clear-brief").checked = !!options.clear_brief;
    $("skills").replaceChildren(el("legend", "Optional task guidance"), ...skills.map(skill => {
      const label = el("label"), input = el("input"); input.type = "checkbox"; input.value = skill.name; input.checked = options.skills.includes(skill.name); label.append(input, el("span", skill.name + " — " + skill.description)); return label;
    }));
  }
  $("worker").append(HW.buddy("anthropic", "builder", "rest"));
  document.querySelectorAll(".station").forEach(button => button.querySelector(".station-art").replaceWith(HW.art(button.dataset.place)));
  $("new-session").onclick = () => $("new-dialog").showModal(); $("welcome-new").onclick = $("new-session").onclick;
  document.querySelectorAll("[data-close]").forEach(button => { button.onclick = () => button.closest("dialog").close(); });
  $("new-form").onsubmit = handle(async event => { event.preventDefault(); const next = await api("/api/workspace", {workspace: $("new-path").value, title: $("new-title").value}); $("new-dialog").close(); sessions.unshift(next); await choose(next.id); });
  $("options-button").onclick = () => { optionsForm(); $("options-dialog").showModal(); };
  $("options-form").onsubmit = handle(async event => {
    event.preventDefault(); options = {provider: $("provider").value, model: $("model").value, approval: $("approval").value, mode: $("mode").value, budget: $("budget").value ? Number($("budget").value) : null, plan: $("plan-file").value, base_url: $("endpoint").value, skills: Array.from($("skills").querySelectorAll("input:checked")).map(n => n.value)};
    localStorage.setItem("lintel.workspace.options", JSON.stringify(options));
    if (options.mode === "project") {
      options.learn_from = $("learn-from").value;
      options.review_rounds = Number($("review-rounds").value);
      options.visual_review = $("visual-review").checked;
      options.clear_brief = $("clear-brief").checked;
    }
    requestId = uid(); await saveDraft(); $("options-dialog").close(); notice("Options saved for the next message.");
  });
  $("composer").onsubmit = handle(async event => {
    event.preventDefault(); if (busy || attached) return;
    if (!sid) { $("new-dialog").showModal(); return; }
    if (!$("prompt").value.trim()) return;
    busy = true; $("send").disabled = true;
    try {
      await saveDraft(); const currentSid = sid;
      await api(route("/messages"), {request_id: requestId, prompt: $("prompt").value, attachments: draft, options});
      resetProjectOptions();
      if (currentSid === sid) { $("prompt").value = ""; draft = []; requestId = uid(); drawAttachments(); await saveDraft(); notice(""); await refresh(); }
    } finally { busy = false; $("send").disabled = false; }
  });
  $("prompt").oninput = handle(async () => { requestId = uid(); await saveDraft(); });
  $("prompt").onkeydown = event => { if ((event.metaKey || event.ctrlKey) && event.key === "Enter") { event.preventDefault(); $("composer").requestSubmit(); } };
  $("attach").onclick = () => $("files").click(); $("files").onchange = handle(async () => { await addFiles($("files").files); $("files").value = ""; });
  $("prompt").onpaste = handle(async event => { if (event.clipboardData.files.length) { event.preventDefault(); await addFiles(event.clipboardData.files); } });
  $("composer").ondragover = event => { event.preventDefault(); $("composer").classList.add("dragging"); };
  $("composer").ondragleave = () => $("composer").classList.remove("dragging");
  $("composer").ondrop = handle(async event => { event.preventDefault(); $("composer").classList.remove("dragging"); await addFiles(event.dataTransfer.files); });
  $("stop").onclick = handle(async () => { await api(route("/stop"), {}); await refresh(); });
  $("follow").onclick = () => { follow = !follow; $("follow").textContent = follow ? "Following live" : "Paused scrolling"; $("follow").setAttribute("aria-pressed", String(follow)); };
  document.querySelectorAll("[data-view]").forEach(button => { button.onclick = () => setView(button.dataset.view); });
  document.querySelectorAll(".station").forEach(button => { button.onclick = () => { const matches = events.filter(e => e.type === "tool_start" && station(e) === button.dataset.place); notice(matches.length ? "Last recorded here: " + describe(matches.at(-1)) : "No recorded tool activity at this station in this run."); }; });
  $("preview-form").onsubmit = handle(async event => { event.preventDefault(); if (!sid) throw new Error("Choose a workspace first."); const next = await api(route("/preview"), {url: $("preview-url").value}); openPreview(next.preview); });
  $("preview-refresh").onclick = () => { const url = $("preview-frame").getAttribute("src"); if (url) openPreview(url); };
  $("preview-copy").onclick = handle(() => copy($("preview-url").value));
  for (const size of ["desktop", "mobile"]) $("preview-" + size).onclick = () => { $("preview-frame-wrap").classList.toggle("mobile", size === "mobile"); for (const other of ["desktop", "mobile"]) $("preview-" + other).setAttribute("aria-pressed", String(size === other)); };
  $("changes-refresh").onclick = handle(changes);
  $("log-run").onchange = handle(async () => { const key = $("log-run").value; resetRun(); if (projectId) { await projectLogs(); } else { runKey = key; startStream(); } });
  $("log-filter").oninput = drawEvents; $("more-logs").onclick = () => { visible += 150; drawEvents(); };
  $("log-copy").onclick = handle(() => copy(filtered().slice(-visible).map(e => JSON.stringify(e)).join("\n")));
  window.addEventListener("resize", () => { if (selectedView === "workspace") moveWorker(lastPlace, "think"); });
  window.addEventListener("pagehide", () => { if (stream) stream.close(); });
  if (logs) { document.body.classList.add("logs-mode"); $("logs-panel").hidden = false; }
  async function init() {
    const value = await api("/api/workspace"); token = value.token; sessions = value.sessions; skills = value.skills;
    if (!sid && sessions.length && !projectId) sid = sessions[0].id;
    await restoreDraft(); sidebar(); await refresh(); if (!sid) connected(true, "Connected · local");
  }
  refreshProjects().catch(() => { $("project-shortcuts").replaceChildren(el("p", "Build list unavailable", "empty-conversations")); });
  init().catch(error => { connected(false, "Could not connect"); notice(error.message); });
  setInterval(async () => {
    if (polling) return;
    polling = true;
    if (Date.now() - projectsUpdated > 20000) refreshProjects().catch(() => {});
    try {
      await refresh(); const list = await api("/api/workspace"); sessions = list.sessions; token = list.token; sidebar();
      const project = state?.messages.find(m => m.id === runKey)?.project_id; if (project) await projectView(project);
      if (runKey && !stream && state?.messages.find(m => m.id === runKey)?.status === "running" && !project) startStream();
    } catch (_) { connected(false, "Disconnected · activity may be stale"); active.clear(); drawWorker(); }
    finally { polling = false; }
  }, 3000);
})();
