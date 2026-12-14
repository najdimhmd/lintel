(function () {
  "use strict";
  const $ = id => document.getElementById(id);
  const el = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = text; if (cls) n.className = cls; return n; };
  const prefs = window.Lintel.values;
  const params = new URLSearchParams(location.search);
  const logs = location.pathname === "/logs";
  let projectId = logs ? params.get("project") : null, projectGeneration = "", polling = false;
  let sid = params.get("session"), state, token, sessions = [], projects = [], skills = [], draft = [], requestId, stream;
  let runKey, offset = 0, events = [], identities = new Set(), active = new Map(), phase = "idle";
  let visible = 150, follow = true, busy = false, version = "", selectedView = "workspace", attached = 0;
  let projectsUpdated = 0, sidebarVersion = "";
  let streamEpoch = 0, lastActivity = Date.now(), lastPlace = "board", options;
  let watchingId, projectSnapshot, projectVersion = "", maker = "", streamLost = false, lastMood = "sleep";
  let completedCalls = [], trailVersion = "";
  const liveStatus = status => ["running", "queued", "stopping"].includes(status);
  const defaults = {provider: "claude-code", model: "claude-opus-5-5", approval: "deny", mode: "task", budget: null, skills: [], plan: "", base_url: ""};
  try { options = {...defaults, ...JSON.parse(localStorage.getItem("lintel.workspace.options") || "{}")}; } catch (_) { options = {...defaults}; }
  const uid = () => crypto.randomUUID().replaceAll("-", "");
  function notice(text) { $("notice").hidden = !text; $("notice").textContent = text || ""; }
  function connected(ok, text) { $("connection").dataset.connected = String(ok); $("connection").textContent = text; }
  async function api(path, body) {
    const result = await fetch(path, body === undefined ? {cache: "no-store", signal: AbortSignal.timeout?.(15000)} : {method: "POST", headers: {"Content-Type": "application/json", "X-Watch-Token": token}, body: JSON.stringify(body)});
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
    const signature = JSON.stringify([sid, sessions.map(item => [item.id, item.title, item.status, item.workspace]), projects.map(item => [item.id, item.name, item.status, !!item.asking, item.passed, item.milestones])]);
    if (signature === sidebarVersion) return;
    sidebarVersion = signature;
    $("sessions").replaceChildren(...sessions.map(item => {
      const button = el("button", item.title); button.setAttribute("aria-current", String(item.id === sid));
      button.append(el("small", item.status + " · " + item.workspace.split("/").filter(Boolean).pop()));
      button.onclick = handle(() => choose(item.id)); return button;
    }));
    if (!sessions.length) $("sessions").append(el("p", "No conversations yet", "empty-conversations"));
    $("project-shortcuts").replaceChildren(...projects.slice(0, prefs.recent).map(item => {
      const link = el("a"); link.href = (logs ? "/logs?project=" : "/p/") + encodeURIComponent(item.id);
      if (item.id === projectId) link.setAttribute("aria-current", "page");
      link.dataset.running = String(item.status === "running");
      link.title = "Build: " + item.name;
      const state = item.asking ? "question" : item.status;
      const labels = {question: "Answer needed", yours: "Review needed", running: "Running",
        failed: "Failed", stopped: "Stopped", waiting: "Waiting", passed: "Passed"};
      link.dataset.state = state;
      const meta = el("small", null, "build-meta");
      meta.append(el("strong", labels[state] || state));
      if (item.milestones) {
        meta.append(el("span", item.passed + " / " + item.milestones));
      }
      link.append(el("span", HW.projectName(item)), meta);
      if (item.milestones) {
        const progress = el("progress");
        progress.max = item.milestones;
        progress.value = item.passed;
        progress.setAttribute("aria-label", HW.projectName(item) + " milestones passed");
        link.append(progress);
      }
      return link;
    }));
    if (!projects.length) $("project-shortcuts").append(el("p", "No project builds yet", "empty-conversations"));
  }
  async function refreshProjects() {
    projectsUpdated = Date.now();
    const value = await api("/api/projects");
    projects = (value.projects || []).slice().sort((a, b) => Number(b.status === "running") - Number(a.status === "running") || (b.updated || 0) - (a.updated || 0));
    sidebar();
    if (!logs && !sid && !watchingId && projects[0]?.status === "running") {
      watchingId = projects[0].id;
      await projectView(watchingId);
    }
  }
  async function choose(id, creating = false) {
    $("browse-work").setAttribute("aria-expanded", "false");
    watchingId = null;
    historyIndex = -1;
    const firstDraft = creating && !sid && !logs;
    if (projectId || (logs && creating)) { location.href = (creating ? "/workspace" : "/logs") + "?session=" + id; return; }
    if (sid !== id && !firstDraft) resetProjectOptions();
    await saveDraft().catch(() => {}); sid = id; state = null; version = ""; resetRun();
    history.replaceState(null, "", (logs ? "/logs" : "/workspace") + "?session=" + sid);
    if (firstDraft) {
      await saveDraft();
      await draftStore({}, "new");
    } else await restoreDraft();
    if (selectedView !== "workspace") setView("workspace");
    $("changes-output").textContent = "Select Changes to inspect this conversation.";
    await refresh(); sidebar();
  }
  const proseTags = new Set(["p", "h1", "h2", "h3", "h4", "h5", "h6", "em", "strong", "s",
    "blockquote", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td"]);
  function messageBody(message) {
    const plain = () => el("div", message.text, "message-text");
    if (!prefs.markdown || !message.formatted) return plain();
    const body = el("div", null, "message-text chat-prose");
    let parent = body;
    for (const [kind, value, start] of message.formatted) {
      if (kind === "open" && proseTags.has(value)) {
        const child = el(value);
        if (value === "ol" && start != null) child.start = start;
        parent.append(child); parent = child;
      } else if (kind === "close" && parent !== body) parent = parent.parentNode;
      else if (kind === "text") parent.append(value);
      else if (kind === "code") parent.append(el("code", value));
      else if (kind === "block") {
        const pre = el("pre"); pre.append(el("code", value)); parent.append(pre);
      } else if (kind === "break") parent.append(el("br"));
      else if (kind === "rule") parent.append(el("hr"));
      else return plain();
    }
    return parent === body ? body : plain();
  }
  function renderSession(next) {
    state = next;
    $("title").textContent = next.title; $("workspace-path").textContent = next.workspace;
    document.querySelector('[data-nav="logs"]').href = "/logs?session=" + sid;
    document.querySelector('[data-nav="workspace"]').href = "/workspace?session=" + sid;
    $("logs-link").href = "/logs?session=" + sid; $("back-workspace").href = "/workspace?session=" + sid;
    $("stop").hidden = !["running", "queued", "stopping"].includes(next.status);
    $("send").textContent = $("stop").hidden ? "Send ↑" : "Queue ↑";
    if (!streamLost) $("run-status").textContent = next.status;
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
        box.append(meta, messageBody(message));
        if (!logs && message.text) {
          const mine = message.role === "user";
          const reuse = el("button", mine ? "Reuse prompt" : "Quote reply", "reuse-text");
          reuse.onclick = () => {
            const input = $("prompt");
            const text = mine ? message.text : message.text.replace(/^/gm, "> ") + "\n\n";
            input.value += (input.value ? "\n\n" : "") + text;
            input.dispatchEvent(new Event("input", {bubbles: true}));
            input.focus(); input.setSelectionRange(input.value.length, input.value.length);
          };
          meta.insertBefore(reuse, button);
        }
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
      $("log-run").value = next.messages.some(m => m.role === "user" && m.id === old) ? old : next.current || next.messages.findLast(m => m.role === "user")?.id || "";
    }
    const userRuns = next.messages.filter(m => m.role === "user");
    const known = userRuns.filter(m => m.result?.cost_usd != null);
    const total = known.reduce((sum, m) => sum + m.result.cost_usd, 0);
    const missing = userRuns.some(m => !["queued", "running", "cancelled"].includes(m.status) && (!m.result || m.result.cost_complete === false || m.result.cost_usd == null));
    $("spend").textContent = known.length ? "$" + total.toFixed(4) + " recorded estimate" + (missing ? " · incomplete" : "") : "No recorded cost yet";
    $("spend").title = "API-equivalent estimate. Subscription cost is not an invoice. Running work may not be included yet.";
    if (document.activeElement !== $("preview-url")) $("preview-url").value = next.preview || "";
    if (!logs && (next.preview || "") !== ($("preview-frame").getAttribute("src") || "")) {
      if (next.preview) openPreview(next.preview);
      else {
        $("preview-frame").removeAttribute("src"); $("preview-external").removeAttribute("href");
        $("preview-status").textContent = "No address selected";
      }
    }
    const key = logs ? $("log-run").value : next.current || userRuns.at(-1)?.id;
    if (logs) logState(key, "No messages in this conversation yet. Select a project or conversation with a run.");
    if (key && key !== runKey) { resetRun(); runKey = key; startStream(); }
    if (!liveStatus(next.status)) active.clear();
    drawWorker();
  }
  async function refresh() {
    if (projectId) { await projectLogs(); return; }
    const id = sid;
    if (id) {
      const next = await api("/api/workspace/" + id + (logs ? "" : "?format=markdown"));
      if (sid !== id) return;
      renderSession(next);
      const pid = next.messages.find(m => m.id === runKey)?.project_id;
      if (pid) await projectView(pid);
    } else if (watchingId) await projectView(watchingId);
    if (streamLost) return;
    connected(true, stream ? "Connected · live events" : "Connected · local");
  }
  function logState(key, message) {
    $("log-empty").hidden = !!key;
    $("log-empty").textContent = key ? "" : message;
    for (const selector of [".log-tools", "#log-scope", "#console-panel"]) document.querySelector(selector).hidden = !key;
  }
  function resetRun() {
    $("console").textContent = ""; $("log-download").hidden = true; $("more-logs").hidden = true;
    $("log-scope").textContent = "Each recorded event appears once. Repeated calls stay separate.";
    projectSnapshot = null; projectVersion = ""; maker = ""; streamLost = false;
    $("watching").hidden = true; $("progress-strip").hidden = true; $("feed-title").textContent = "Activity"; $("follow").hidden = false;
    lastActivity = Date.now(); completedCalls = []; drawTrail();
    streamEpoch++; if (stream) stream.close(); stream = null; runKey = null; offset = 0; events = []; identities = new Set(); active.clear(); phase = "idle"; visible = 150;
    $("activity").replaceChildren(); $("full-log").replaceChildren(); $("project-link").hidden = true;
  }
  function startStream() {
    if (!sid || !runKey) return;
    const message = state.messages.find(m => m.id === runKey);
    if (message?.project_id) return;
    const epoch = ++streamEpoch, key = runKey, sessionId = sid;
    $("log-download").hidden = false; $("log-download").href = route("/download/" + key);
    stream = new EventSource(route("/stream/" + key) + "?after=" + offset);
    function consume(event) {
      if (epoch !== streamEpoch) return;
      streamLost = false;
      connected(true, "Connected · live events");
      const packet = JSON.parse(event.data); offset = packet.offset;
      if (packet.project_id) {
        stream.close(); stream = null; refresh().catch(() => disconnected()); return;
      }
      for (const record of packet.events) {
        const identity = record.id;
        if (identity && identities.has(identity)) continue;
        if (identity) identities.add(identity);
        events.push(record); lastActivity = record.time ? record.time * 1000 : Date.now();
        if (record.type === "run_start") maker = /claude/i.test(record.model) ? "claude" : /gpt|openai/i.test(record.model) ? "openai" : "";
        if (record.type === "tool_start") { active.set(record.call_id, record); phase = "tool"; }
        if (record.type === "tool_result") {
          const call = active.get(record.call_id);
          if (call) {
            completedCalls.push({...call, error: record.is_error || (record.exit_code != null && record.exit_code !== 0)});
            if (completedCalls.length > 100) completedCalls.shift();
          }
          active.delete(record.call_id);
        }
        if (record.type === "model_start") phase = "thinking";
        if (record.type === "model_call") phase = "responding";
        if (record.type === "run_end") { phase = "done"; active.clear(); }
      }
      if (events.length > 10000) { events = events.slice(-10000); identities = new Set(events.map(e => e.id).filter(Boolean)); $("log-scope").textContent = "Showing the latest 10,000 events. Download includes the complete recorded log."; }
      if (packet.events.length) { drawEvents(); drawTrail(); }
      if (event.type === "finish") active.clear();
      drawWorker();
      if (event.type === "finish") {
        stream.close(); stream = null; active.clear();
        api("/api/workspace/" + sessionId + "/console/" + key).then(value => { if (epoch === streamEpoch) $("console").textContent = value.text; }).catch(() => {});
        refresh().catch(() => {});
      }
    }
    stream.addEventListener("activity", consume); stream.addEventListener("finish", consume);
    stream.onerror = () => { if (epoch === streamEpoch) { streamLost = true; disconnected(); } };
  }
  async function projectView(pid) {
    const epoch = streamEpoch;
    const project = await api("/api/projects/" + encodeURIComponent(pid));
    if (epoch !== streamEpoch || (watchingId || state?.messages.find(m => m.id === runKey)?.project_id) !== pid) return;
    $("log-download").hidden = true;
    if (logs) {
      const link = el("a", "Open project logs ↗"); link.href = "/logs?project=" + encodeURIComponent(pid);
      $("full-log").replaceChildren(el("p", "This project has separate builder and reviewer runs."), link);
      return;
    }
    const path = "/logs?project=" + encodeURIComponent(pid);
    document.querySelector('[data-nav="logs"]').href = path;
    $("logs-link").href = path;
    projectSnapshot = project;
    const listed = projects.find(item => item.id === pid);
    if (listed && (listed.status !== project.status || listed.passed !== project.passed ||
        listed.milestones !== project.milestones || !!listed.asking !== !!project.asking)) {
      Object.assign(listed, {status: project.status, asking: project.asking, passed: project.passed, milestones: project.milestones});
      sidebar();
    }
    $("watching").hidden = !watchingId;
    if (watchingId) $("watching").textContent = "Watching " + HW.projectName(project);
    $("project-link").hidden = false; $("project-link").href = "/p/" + encodeURIComponent(pid);
    $("progress-strip").hidden = !project.milestones;
    $("milestone-progress").max = project.milestones || 1;
    $("milestone-progress").value = project.passed;
    $("milestone-count").textContent = project.passed + " / " + project.milestones + " milestones passed";
    const stones = project.stones || [];
    const signature = JSON.stringify(stones.map(s => [s.id, s.title, s.status, s.stage, s.found]));
    if (signature !== projectVersion) {
      projectVersion = signature;
      $("feed-title").textContent = "Milestones"; $("follow").hidden = true;
      $("activity").replaceChildren(...stones.map(stone => {
        const row = el("div", null, "event milestone");
        const label = stone.status === "running" ? stone.stage : stone.status;
        row.append(el("span", stone.title || stone.id), el("small", label));
        row.dataset.status = stone.status; return row;
      }));
    }
    active.clear();
    const agent = project.agents?.[0];
    if (agent) {
      completedCalls = (agent.turns || []).flatMap(turn => turn.calls
        .map((call, i) => ({...call, error: call.error || (call.exit != null && call.exit !== 0), id: [agent.stage, agent.name, turn.turn, i].join("/")})))
        .filter(c => c.seconds != null).slice(-100);
      drawTrail();
    }
    if (project.status === "running" && project.final?.state === "checking") {
      active.set("final", {place: "bench", what: "Running final checks"});
    } else if (project.status === "running" && agent) {
      if (agent.phase === "checking") active.set("check", {place: "bench", what: "Checking the milestone"});
      else for (const call of agent.active_calls || []) active.set(call.call_id || call.what, call);
    }
    drawWorker();
  }
  async function projectLogs() {
    const base = "/api/projects/" + encodeURIComponent(projectId);
    const project = await api(base);
    $("title").textContent = HW.projectName(project) + " · Logs"; $("workspace-path").textContent = project.workspace;
    $("back-workspace").href = "/p/" + encodeURIComponent(projectId); $("back-workspace").textContent = "Back to milestone workshop ↗";
    const runs = (project.stones || []).flatMap(stone => stone.runs.map(run => ({...run, title: stone.title || stone.id})));
    for (const agent of project.agents || []) if (!runs.some(r => r.stage === agent.stage && r.name === agent.name)) runs.push({...agent, kind: agent.role});
    const activeRun = project.agents?.[0];
    const optionsKey = runs.map(r => r.stage + "/" + r.name).join("|");
    if (version !== optionsKey) {
      version = optionsKey; const old = $("log-run").value;
      $("log-run").replaceChildren(...runs.map(run => { const option = el("option", run.title + " · " + run.kind + " · " + run.name); option.value = run.stage + "/" + run.name; return option; }));
      const latest = activeRun || runs.at(-1);
      $("log-run").value = runs.some(r => r.stage + "/" + r.name === old) ? old
        : latest ? latest.stage + "/" + latest.name : "";
    }
    const key = $("log-run").value;
    logState(key, "No agent run has been recorded yet.");
    if (!key) { resetRun(); connected(true, "Connected · local"); return; }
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
    if (packet.reset || packet.events.length) drawEvents();
    connected(true, "Connected · recorded events");
  }
  function station(record) {
    if (record.place) return record.place;
    const name = record.name || "", command = record.arguments?.command || record.arguments?.cmd || "";
    if (/plan/.test(name)) return "board";
    if (/write|edit|patch/.test(name)) return "desk";
    if (/browser|web|search_web|fetch/.test(name)) return "window";
    if (/bash|exec|shell/.test(name)) return /(^|[\s/;&|(])(pytest|py\.test|tox|nox|jest|vitest|mocha|rspec|phpunit|ctest)\b|\b(go|cargo|npm|pnpm|yarn|bun|dotnet|mix|gradle|mvn|make|just)\s+(run\s+)?test|\bunittest\b/.test(command) ? "bench" : "terminal";
    return "shelf";
  }
  function describe(record) {
    const args = record.arguments || {};
    return record.brief || record.what || args.command || args.cmd || args.path || args.file_path || args.url || args.query || record.text || record.error || record.reason || record.stop_reason || record.name || record.type;
  }
  const actions = {bench: "Running checks", desk: "Editing files", terminal: "Running a command", shelf: "Reading files", window: "Browsing the web", board: "Updating the plan"};
  const moods = {desk: "write", shelf: "read", terminal: "type", bench: "type", window: "look", board: "think"};
  function drawTrail() {
    const recent = completedCalls.slice(-4);
    const version = JSON.stringify(recent.map(c => [c.id, c.error]));
    if (trailVersion === version) return;
    trailVersion = version;
    $("recent-tools").hidden = !recent.length;
    $("tool-trail").replaceChildren(...recent.map(call => {
      const place = station(call);
      const label = document.querySelector('.station[data-place="' + place + '"] strong').textContent;
      const item = el("span", (call.error ? "× " : "✓ ") + label);
      item.title = (call.error ? "Error · " : "Finished · ") + describe(call);
      item.classList.toggle("error", !!call.error);
      return item;
    }));
  }
  function moveWorker(place, mood) {
    lastPlace = place; lastMood = mood;
    const target = document.querySelector('.station[data-place="' + place + '"]');
    if (!target || selectedView !== "workspace" || logs) return;
    const worker = $("worker");
    const x = target.offsetLeft + target.offsetWidth * (target.dataset.place === "window" ? .36 : .64) - worker.offsetWidth / 2;
    const y = target.offsetTop + target.offsetHeight * .94 - worker.offsetHeight;
    if (worker.dataset.at && worker.dataset.at !== place && !HW.still()) worker.classList.add("walking");
    worker.style.transform = "translate(" + x + "px," + y + "px)";
    HW.set(worker.firstChild, "mood", mood);
    worker.dataset.at = place;
  }
  function showActivity(status, agent, current) {
    const running = liveStatus(status);
    const location = current ? station(current) : "board";
    const role = agent?.role === "reviewer" ? "reviewer" : "builder";
    const buddy = $("worker").firstChild;
    HW.set(buddy, "r", role); HW.set(buddy, "b", HW.tone(agent?.start?.maker || maker));
    $("role-label").textContent = running ? [role, agent?.strategy, ...(agent?.skills || [])].filter(Boolean).join(" / ") : "Workshop";
    $("run-status").textContent = status; $("run-status").dataset.live = String(running);
    $("parallel").textContent = running && active.size > 1 ? active.size + " tools" : "";
    const places = new Set(running ? Array.from(active.values(), station) : []);
    document.querySelectorAll(".station").forEach(button => {
      const on = places.has(button.dataset.place);
      button.classList.toggle("active", on);
      if ($("station-dialog").open && $("station-dialog").dataset.place === button.dataset.place) stationDetails(button);
      button.querySelector("small").textContent = on ? "Active now" : button.dataset.caption;
    });
    const mood = !running ? (status === "failed" ? "sad" : "sleep") : current ? moods[location] : role === "reviewer" ? "look" : "think";
    moveWorker(running ? location : "board", mood);
  }
  function disconnected() {
    connected(false, "Disconnected · reconnecting");
    showActivity("Offline");
    $("activity-title").textContent = "Waiting for a connection";
    $("activity-label").textContent = "Activity paused";
    $("activity-detail").textContent = "The run may still be working.";
  }
  function drawWorker() {
    if (logs || streamLost) return;
    const project = projectSnapshot;
    if (!project && state?.messages.find(m => m.id === runKey)?.project_id) return;
    const status = project?.status || state?.status || "Idle";
    const running = liveStatus(status);
    const agent = running && project?.agents?.[0];
    const current = running && active.values().next().value;
    const action = current && actions[station(current)];
    const last = events.at(-1);
    showActivity(status, agent, current);
    const title = agent?.title || (project && HW.projectName(project));
    $("activity-title").textContent = title || action || (running ? "Working on your task" : state ? "Task overview" : "Ready when you are");
    const label = action || (running ? (agent?.doing?.state === "thinking" || phase === "thinking" ? "Waiting for the model" : "Waiting for the next event") : "No active tools");
    $("activity-label").textContent = current && !project ? current.name : label;
    $("activity-detail").textContent = current ? String(describe(current)).slice(0, 220)
      : agent?.doing?.state === "tool" ? "Last requested · " + describe(agent.doing)
      : project ? agent?.checks?.[0] || "Open the workshop for checks and review findings."
      : running ? "Last update " + Math.max(0, Math.floor((Date.now() - lastActivity) / 1000)) + "s ago"
      : last ? "Last event · " + last.type.replaceAll("_", " ") : "Tool activity will appear here.";
  }
  function eventNode(record) {
    const node = el("details", null, "event" + (record.is_error || /error|failed/.test(record.type) ? " error" : ""));
    if (record.id) node.dataset.eventId = record.id;
    const summary = el("summary"), time = record.time ? new Date(record.time * 1000).toLocaleTimeString() : "+" + Number(record.t || 0).toFixed(1) + "s";
    summary.append(el("time", time), el("span", record.type.replaceAll("_", " "), "kind"), el("span", String(describe(record)).slice(0, 180), "description"));
    node.append(summary);
    node.addEventListener("toggle", () => {
      if (node.open && !node.querySelector("pre")) node.append(el("pre", JSON.stringify(record, null, 2)));
    });
    return node;
  }
  function filtered() {
    const query = logs && $("log-filter").value.toLowerCase();
    return query ? events.filter(e => JSON.stringify(e).toLowerCase().includes(query)) : events;
  }
  let eventRows = new WeakMap();
  function drawEvents() {
    const target = logs ? $("full-log") : $("activity");
    const list = filtered(), nextRows = new WeakMap();
    const rows = list.slice(logs ? -visible : -100).map(record => {
      const node = eventRows.get(record) || eventNode(record);
      nextRows.set(record, node);
      return node;
    });
    eventRows = nextRows;
    const keep = new Set(rows);
    for (const child of Array.from(target.children)) if (!keep.has(child)) child.remove();
    rows.forEach((row, i) => {
      if (target.children[i] !== row) target.insertBefore(row, target.children[i] || null);
    });
    if (!logs && follow) target.scrollTop = target.scrollHeight;
    if (logs) {
      $("more-logs").hidden = list.length <= visible;
      $("more-logs").textContent = "Show earlier events (" + Math.max(0, list.length - visible) + ")";
    }
  }
  function openPreview(url) {
    $("preview-frame").src = url; $("preview-external").href = url;
    $("preview-status").textContent = "Preview requested · " + new URL(url).host;
  }
  async function changes() {
    if (!sid) return;
    const id = sid;
    $("changes-output").textContent = "Reading changes…";
    const result = await api(route("/changes"));
    if (sid === id) $("changes-output").textContent = result.text;
  }
  function setView(name) {
    selectedView = name; for (const view of ["workspace", "preview", "changes"]) $(view === "workspace" ? "workshop-panel" : view + "-panel").hidden = view !== name;
    document.querySelectorAll("[data-view]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.view === name)));
    if (name === "changes") changes().catch(error => notice(error.message));
    if (name === "workspace") drawWorker();
  }
  function runSummary() {
    const project = options.mode === "project";
    const parts = [project ? "Next project" : "Next task", options.model, options.budget ? "$" + options.budget + " limit" : "No budget limit"];
    if (project && options.plan) parts.push(options.plan);
    if (options.visual_review) parts.push("Visual review");
    if (options.learn_from) parts.push("Reuse checks");
    if (options.clear_brief) parts.push("Replace brief");
    if (options.approval === "auto") parts.push("Auto-approval");
    $("run-summary").replaceChildren(...parts.map(part => el("span", part)));
  }
  function resetProjectOptions() {
    delete options.visual_review;
    delete options.clear_brief;
    delete options.review_rounds;
    delete options.learn_from;
    runSummary();
  }
  $("mode").onchange = () => {
    const task = $("mode").value === "task";
    $("plan-label").hidden = $("plan-file").disabled = task;
    $("project-controls").hidden = $("project-controls").disabled = task;
    $("mode-detail").textContent = task ? "Run one task without an independent reviewer." : "Build and review each milestone against your brief.";
  };
  $("provider").onchange = () => {
    const local = $("provider").value === "local";
    $("endpoint-label").hidden = !local && !$("endpoint").value;
    $("endpoint").required = local;
  };
  $("skills").onchange = () => {
    const count = $("skills").querySelectorAll("input:checked").length;
    $("skill-count").textContent = count ? count + " selected" : "None selected";
  };
  function optionsForm() {
    for (const [id, key] of [["provider", "provider"], ["model", "model"], ["approval", "approval"], ["mode", "mode"], ["budget", "budget"], ["plan-file", "plan"], ["endpoint", "base_url"]]) $(id).value = options[key] ?? "";
    $("mode").onchange(); $("provider").onchange();
    $("learn-from").replaceChildren(new Option("Current project only", ""), ...projects.map(p => new Option(HW.projectName(p) + " · " + p.name, p.id)));
    $("learn-from").value = options.learn_from || "";
    $("review-rounds").value = options.review_rounds ?? 2;
    $("visual-review").checked = !!options.visual_review;
    $("clear-brief").checked = !!options.clear_brief;
    $("skills").replaceChildren(...skills.map(skill => {
      const label = el("label"), input = el("input"); input.type = "checkbox"; input.value = skill.name; input.checked = options.skills.includes(skill.name); label.className = "choice";
      const text = el("span", skill.name.replaceAll("-", " ")); text.append(el("small", skill.description));
      label.append(input, text); return label;
    }));
    $("skills").onchange();
    $("guidance").open = false;
  }
  runSummary();
  $("browse-work").onclick = () => {
    const button = $("browse-work");
    button.setAttribute("aria-expanded", String(button.getAttribute("aria-expanded") !== "true"));
  };
  $("worker").append(HW.buddy("", "builder", "sleep"));
  $("worker").ontransitionend = event => {
    if (event.target === $("worker")) $("worker").classList.remove("walking");
  };
  document.querySelectorAll(".station").forEach(button => {
    button.dataset.caption = button.querySelector("small").textContent;
    button.querySelector(".station-art").replaceWith(HW.art(button.dataset.place));
  });
  function switchResults() {
    const query = $("switch-query").value.trim().toLowerCase();
    const list = $("switch-results");
    const rows = [];
    for (const item of [...sessions, ...projects]) {
      const conversation = item.title != null;
      const title = conversation ? item.title : HW.projectName(item);
      const type = conversation ? "Conversation" : "Project";
      if (![title, item.name, type, item.workspace].join(" ").toLowerCase().includes(query)) continue;
      const row = el("button");
      row.append(el("span", title), el("small", type + " · " + item.status));
      row.title = item.workspace;
      row.onclick = handle(async () => {
        $("switch-dialog").close();
        if (conversation) await choose(item.id);
        else location.href = (logs ? "/logs?project=" : "/p/") + encodeURIComponent(item.id);
      });
      rows.push(row);
    }
    list.replaceChildren(...(rows.length ? rows : [el("p", "No matching conversations or projects.", "hint")]));
  }
  $("jump").querySelector("kbd").textContent = /Mac/.test(navigator.platform) ? "⌘ K" : "Ctrl K";
  $("jump").onclick = () => {
    $("switch-query").value = ""; switchResults(); $("switch-dialog").showModal();
    $("switch-results").scrollTop = 0;
  };
  $("switch-query").oninput = switchResults;
  $("switch-dialog").onkeydown = event => {
    if (event.key === "Escape") { event.preventDefault(); $("switch-dialog").close(); return; }
    const rows = [$("switch-query"), ...$("switch-results").querySelectorAll("button")];
    const i = rows.indexOf(document.activeElement);
    if (event.key === "Enter" && i === 0) { event.preventDefault(); rows[1]?.click(); }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      rows[(i + (event.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length].focus();
    }
  };
  document.addEventListener("keydown", event => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k" && !document.querySelector("dialog[open]")) {
      event.preventDefault(); $("jump").click();
    }
  });
  function preferences(event) {
    $("composer-hint").textContent = (prefs.enter ? "Enter to send · Shift+Enter for a new line" :
      "Ctrl/⌘+Enter to send · Enter for a new line") + (prefs.history ? " · ↑ to recall" : "");
    if (event?.detail === "recent" || event?.detail === "reset") { sidebarVersion = ""; sidebar(); }
    if (!logs && state && ["reset", "markdown"].includes(event?.detail)) { version = ""; renderSession(state); }
  }
  preferences();
  window.addEventListener("preferences", preferences);
  const wizard = $("project-guide");
  const guideBody = $("guide-body"), guideActions = $("guide-actions");
  let planDraft, pending = false;
  function guideButton(title, fn, cls) {
    const b = el("button", title, cls);
    b.type = "button";
    b.onclick = () => guideRun(fn);
    return b;
  }
  async function guideRun(fn) {
    if (pending) return;
    pending = true;
    $("guide-error").textContent = "";
    wizard.setAttribute("aria-busy", "true");
    try { await fn(); }
    catch (error) { $("guide-error").textContent = error.message; }
    finally { pending = false; wizard.removeAttribute("aria-busy"); }
  }
  function guideScreen(heading, text, title) {
    $("guide-step").textContent = heading;
    $("guide-title").textContent = title;
    $("guide-caption").textContent = text;
    guideBody.replaceChildren();
    guideActions.replaceChildren();
    $("guide-progress").hidden = true;
    $("guide-scroll").scrollTop = 0;
    $("guide-title").focus({preventScroll:true});
  }
  const guideApi = (action, fields = {}) => api("/api/workspace/wizard",
    {action, id: planDraft?.id, rev: planDraft?.rev, ...fields});
  async function guideHome() {
    const {drafts} = await guideApi("list");
    if (!drafts.length) return guideLoad();
    guideScreen("Project planner", "Pick up where you left off in Terminal or Workspace.", "Your projects");
    guideBody.append(guideButton("＋  New plan", () => guideLoad(), "primary"));
    for (const d of drafts) {
      const row = guideButton(d.name, () => guideLoad(d.id), "guide-row");
      row.append(el("small", (d.session ? "Build" : "Draft") + " · " + d.id.slice(0, 8) + (d.folder ? " · " + d.folder : "")));
      guideBody.append(row);
    }
  }
  async function guideLoad(id) {
    planDraft = await guideApi(id ? "get" : "new", {id});
    guideQuestion();
  }
  function guideQuestion(key = planDraft.next) {
    if (!key) return guideReview();
    const d = planDraft, index = d.questions.findIndex(q => q.key === key), q = d.questions[index];
    const old = d.answers[key] ?? q.default;
    guideScreen("Question " + (index + 1) + " of " + d.questions.length + " · Saved locally", q.hint, q.title);
    const bar = $("guide-progress");
    bar.hidden = false; bar.max = d.questions.length; bar.value = index + 1;
    async function save(value) {
      planDraft = await guideApi(d.session ? "budget" : "answer", {key, value});
      guideQuestion();
    }
    const group = el("div", null, "guide-options");
    if (q.choices.length) {
      guideBody.append(group);
      for (const value of q.choices) {
        const choice = guideButton(value, () => save(value), "guide-choice");
        choice.setAttribute("aria-label", value);
        choice.setAttribute("aria-pressed", String(old === value));
        choice.onkeydown = event => {
          const delta = {ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1}[event.key];
          if (!delta) return;
          event.preventDefault();
          group.children[(q.choices.indexOf(value) + delta + q.choices.length) % q.choices.length].focus();
        };
        group.append(choice);
        if (value === old || (!old && value === q.choices[0])) choice.focus();
      }
    }
    guideActions.append(guideButton(index || !d.next ? "Back" : "Close", () => {
      if (d.session || !d.next) return guideReview();
      return index ? guideQuestion(d.questions[index-1].key) : wizard.close();
    }));
    const spacer = el("span", null, "spacer"); guideActions.append(spacer);
    if (["research","stack","level"].includes(key) && d.next && !d.follow) {
      guideActions.append(guideButton("Use recommended settings", async () => {
        planDraft = await guideApi("defaults"); guideQuestion();
      }));
    }
    if (q.optional) guideActions.append(guideButton("Skip", () => save("")));
    if (!q.choices.length || q.custom) {
      const single = ["folder", "budget"].includes(key);
      const input = el(single ? "input" : "textarea");
      input.setAttribute("aria-labelledby", "guide-title");
      input.maxLength = 1800;
      input.placeholder = q.custom ? "Or write your own…" : q.optional ? "Optional" : "Type your answer…";
      input.value = q.choices.includes(old) ? "" : old;
      if (!single) input.rows = q.custom ? 2 : 4;
      const next = guideButton("Continue", () => save(input.value || (q.custom ? old : "")), "primary");
      input.onkeydown = event => {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); next.click(); }
      };
      guideBody.append(input);
      guideActions.append(next);
      if (!q.choices.length || input.value || (!old && !q.optional)) input.focus();
      input.oninput = () => {
        for (const choice of group.children) choice.setAttribute("aria-pressed",
          String(!input.value && choice.textContent === old));
      };
    }
    if (d.answers[key] && (d.follow || ["idea","kind","path","mode","flow","audience","folder"].includes(key)))
      guideBody.append(el("p", "Changing this answer resets dependent choices. Review them before building."));
  }
  function guideReview() {
    const d = planDraft;
    guideScreen("Plan review · " + d.id.slice(0, 8), d.policy, d.plan.name);
    const summary = el("section", null, "guide-summary");
    summary.append(el("strong", d.answers.idea), el("p", d.answers.folder),
      el("p", d.branch + " · " + d.engine.provider + " / " + d.engine.model));
    if (d.planning) summary.append(el("p", d.planning));
    if (d.status) summary.append(el("strong", "Build · " + d.status));
    guideBody.append(summary);
    if (Object.keys(d.removed || {}).length) {
      const removed = el("details");
      removed.append(el("summary", "No longer in scope after edits"));
      for (const text of Object.values(d.removed)) removed.append(el("p", text));
      guideBody.append(removed);
    }
    const answers = el("details");
    answers.append(el("summary", d.session ? "View answers" : "Review & edit answers"));
    for (const q of d.questions) {
      const line = guideButton(q.title, () => guideQuestion(q.key), "guide-row");
      line.disabled = Boolean(d.session);
      line.append(el("small", d.answers[q.key] || "Skipped"));
      answers.append(line);
    }
    const brief = el("details");
    brief.append(el("summary", "Instructions for the builder and reviewer"), el("p", d.plan.goal));
    guideBody.append(answers, brief, el("h3", "Milestones"));
    for (const m of d.plan.milestones) {
      const detail = el("details", null, "guide-stage");
      detail.append(el("summary", m.title), el("p", m.task));
      guideBody.append(detail);
      for (const c of m.criteria) guideBody.append(el("p", c, "guide-criterion"));
    }
    const check = el("details");
    check.append(el("summary", "Test each milestone · " + d.answers.stack), el("code", d.plan.final[0]));
    guideBody.append(check);
    if (d.can_resume) guideBody.append(guideButton("Change cumulative budget", () => guideQuestion("budget")));
    if (d.files.length) guideBody.append(el("p", "Reference files · " + d.files.join(", ")));
    if (!d.session) {
      const tools = el("div", null, "guide-tools");
      const file = el("input"); file.type = "file"; file.multiple = true; file.hidden = true;
      file.accept = $("files").accept;
      file.onchange = () => guideRun(async () => {
        if (file.files.length > 4) throw new Error("Choose up to four files.");
        const files = await Promise.all(Array.from(file.files, async f => {
          if (f.size > 4000000) throw new Error("Choose files under 4 MB.");
          const data = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result.split(",")[1]);
            reader.onerror = () => reject(reader.error);
            reader.readAsDataURL(f);
          });
          return {name:f.name, data};
        }));
        planDraft = await guideApi("files", {files}); guideReview();
      });
      tools.append(file, guideButton(d.files.length ? "Replace files" : "＋ Attach references", () => file.click()));
      if (d.files.length) tools.append(guideButton("Clear files", async () => {
        planDraft = await guideApi("files", {files:[]}); guideReview();
      }));
      if (d.engine.ready && !d.follow) tools.append(guideButton("Ask for a follow-up", async () => {
        if (!confirm("Send your brief answers to " + d.engine.model + " for one follow-up? This may cost extra. Files and the folder path stay local.")) return;
        $("guide-caption").textContent = "Thinking about your brief…";
        try { planDraft = await guideApi("suggest"); guideQuestion(); }
        finally { if (!planDraft.follow) $("guide-caption").textContent = d.policy; }
      }));
      guideBody.append(tools);
    }
    if (!d.engine.ready) guideBody.append(el("p", d.engine.setup));
    if (d.answers.path === "Explore an idea") guideBody.append(guideButton("Choose where to build", () => guideQuestion("path")));
    guideBody.append(el("p", "Builds run locally on a dedicated branch. New projects get an empty first commit. Cost and duration are unknown. A call in progress may exceed the budget."));
    guideActions.append(guideButton("Save & close", () => wizard.close()), el("span", null, "spacer"));
    if (d.session) guideActions.append(guideButton("Open session", async () => { wizard.close(); await choose(d.session); }));
    if (d.engine.ready && d.can_resume !== false && d.answers.path !== "Explore an idea") {
      guideActions.append(guideButton(d.session ? "Continue build" : "Approve & build", async () => {
        if (!confirm("Allow automatic file edits, local commands and Git commits in " + d.answers.folder + "?\n\n" + d.policy + ". A call in progress can exceed the budget.")) return;
        planDraft = await guideApi("start", {engine:d.engine, allow_build:true});
        wizard.close(); await choose(planDraft.session);
      }, "primary"));
    }
  }
  $("new-project").onclick = $("welcome-plan").onclick = () => {
    if (!wizard.open) wizard.showModal();
    guideRun(guideHome);
  };
  $("new-session").onclick = () => $("new-dialog").showModal(); $("welcome-new").onclick = $("new-session").onclick;
  document.querySelectorAll("[data-close]").forEach(button => { button.onclick = () => button.closest("dialog").close(); });
  $("new-form").onsubmit = handle(async event => { event.preventDefault(); const next = await api("/api/workspace", {workspace: $("new-path").value, title: $("new-title").value}); $("new-dialog").close(); sessions.unshift(next); await choose(next.id, true); });
  $("options-button").onclick = () => { optionsForm(); $("options-dialog").showModal(); document.querySelector(".option-body").scrollTop = 0; };
  $("options-form").onsubmit = handle(async event => {
    event.preventDefault(); options = {provider: $("provider").value, model: $("model").value, approval: $("approval").value, mode: $("mode").value, budget: $("budget").value ? Number($("budget").value) : null, plan: $("plan-file").value, base_url: $("endpoint").value, skills: Array.from($("skills").querySelectorAll("input:checked")).map(n => n.value)};
    localStorage.setItem("lintel.workspace.options", JSON.stringify(options));
    if (options.mode === "project") {
      options.learn_from = $("learn-from").value;
      options.review_rounds = Number($("review-rounds").value);
      options.visual_review = $("visual-review").checked;
      options.clear_brief = $("clear-brief").checked;
    }
    runSummary(); requestId = uid(); await saveDraft(); $("options-dialog").close();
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
  let historyIndex = -1;
  $("prompt").addEventListener("input", () => { historyIndex = -1; });
  $("prompt").addEventListener("keydown", event => {
    const input = event.currentTarget;
    if (!prefs.history || event.isComposing || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey ||
        !["ArrowUp", "ArrowDown"].includes(event.key) || input.selectionStart !== input.selectionEnd) return;
    const prompts = (state?.messages || []).filter(m => m.role === "user").reverse();
    const up = event.key === "ArrowUp";
    if (historyIndex < 0 && (input.value || !up)) return;
    if (historyIndex >= 0 && (input.value !== prompts[historyIndex]?.text ||
        input.selectionStart !== input.value.length)) { historyIndex = -1; return; }
    const index = historyIndex + (up ? 1 : -1);
    if (index >= prompts.length) return;
    event.preventDefault();
    input.value = prompts[index]?.text || "";
    input.setSelectionRange(input.value.length, input.value.length);
    input.dispatchEvent(new Event("input", {bubbles: true}));
    historyIndex = index;
  });
  $("prompt").onkeydown = event => {
    if ((!prefs.enter && !event.metaKey && !event.ctrlKey) || event.key !== "Enter" || event.isComposing || event.keyCode === 229 ||
        event.shiftKey || event.altKey || event.defaultPrevented) return;
    event.preventDefault();
    if (!event.repeat && $("prompt").value.trim()) $("composer").requestSubmit();
  };
  $("attach").onclick = () => $("files").click(); $("files").onchange = handle(async () => { await addFiles($("files").files); $("files").value = ""; });
  $("prompt").onpaste = handle(async event => { if (event.clipboardData.files.length) { event.preventDefault(); await addFiles(event.clipboardData.files); } });
  $("composer").ondragover = event => { event.preventDefault(); $("composer").classList.add("dragging"); };
  $("composer").ondragleave = () => $("composer").classList.remove("dragging");
  $("composer").ondrop = handle(async event => { event.preventDefault(); $("composer").classList.remove("dragging"); await addFiles(event.dataTransfer.files); });
  $("stop").onclick = handle(async () => { await api(route("/stop"), {}); await refresh(); });
  $("follow").onclick = () => { follow = !follow; $("follow").textContent = follow ? "Following live" : "Paused scrolling"; $("follow").setAttribute("aria-pressed", String(follow)); };
  document.querySelectorAll("[data-view]").forEach(button => { button.onclick = () => setView(button.dataset.view); });
  function stationDetails(button) {
    const here = call => station(call) === button.dataset.place;
    const busy = $("run-status").dataset.live === "true" ? Array.from(active.values()).filter(here) : [];
    const recent = completedCalls.filter(here).slice(-6).reverse();
    $("station-name").textContent = button.querySelector("strong").textContent;
    const rows = [...busy.map(c => el("li", "Active · " + describe(c))),
      ...recent.map(c => el("li", (c.error ? "Error · " : "Finished · ") + describe(c)))];
    $("station-list").replaceChildren(...(rows.length ? rows : [el("li", "No recent calls at this station.")]));
  }
  document.querySelectorAll(".station").forEach(button => {
    button.onclick = () => {
      $("station-dialog").dataset.place = button.dataset.place;
      stationDetails(button);
      $("station-dialog").showModal();
    };
  });
  $("preview-form").onsubmit = handle(async event => {
    event.preventDefault();
    const id = sid;
    if (!id) throw new Error("Choose a workspace first.");
    const next = await api(route("/preview"), {url: $("preview-url").value});
    if (id === sid) openPreview(next.preview);
  });
  $("preview-refresh").onclick = () => { const url = $("preview-frame").getAttribute("src"); if (url) openPreview(url); };
  $("preview-copy").onclick = handle(() => copy($("preview-url").value));
  for (const size of ["desktop", "mobile"]) $("preview-" + size).onclick = () => { $("preview-frame-wrap").classList.toggle("mobile", size === "mobile"); for (const other of ["desktop", "mobile"]) $("preview-" + other).setAttribute("aria-pressed", String(size === other)); };
  $("changes-refresh").onclick = handle(changes);
  $("log-run").onchange = handle(async () => { const key = $("log-run").value; resetRun(); if (projectId) { await projectLogs(); } else { runKey = key; startStream(); await refresh(); } });
  $("log-filter").oninput = drawEvents; $("more-logs").onclick = () => { visible += 150; drawEvents(); };
  $("log-copy").onclick = handle(() => copy(filtered().slice(-visible).map(e => JSON.stringify(e)).join("\n")));
  new ResizeObserver(() => moveWorker(lastPlace, lastMood)).observe($("scene"));
  window.addEventListener("pagehide", () => { if (stream) stream.close(); stream = null; });
  window.addEventListener("pageshow", event => { if (event.persisted) schedule(); });
  if (logs) {
    document.body.classList.add("logs-mode"); $("logs-panel").hidden = false;
    $("title").textContent = "Run logs"; $("workspace-path").textContent = "Browse recorded tool calls and results.";
    logState(null, "Select a conversation or project from the sidebar to inspect its runs.");
  }
  async function init() {
    const value = await api("/api/workspace"); token = value.token; sessions = value.sessions; skills = value.skills;
    if (!sid && sessions.length && !projectId) sid = sessions[0].id;
    await restoreDraft(); sidebar(); await refresh();
  }
  init().catch(error => { connected(false, "Could not connect"); notice(error.message); }).then(() => {
    refreshProjects().catch(() => { $("project-shortcuts").replaceChildren(el("p", "Build list unavailable", "empty-conversations")); })
      .finally(() => { document.documentElement.dataset.ready = logs ? "logs" : "workspace"; });
  });
  let lastList = 0;
  async function poll() {
    if (polling) return;
    polling = true;
    const wasRunning = liveStatus(state?.status);
    try {
      await refresh();
      if (Date.now() - lastList > 3000) {
        lastList = Date.now();
        const list = await api("/api/workspace"); sessions = list.sessions; token = list.token; sidebar();
      }
      if (Date.now() - projectsUpdated > (wasRunning || watchingId ? 5000 : 15000) || wasRunning !== liveStatus(state?.status)) refreshProjects().catch(() => {});
      const message = state?.messages.find(m => m.id === runKey);
      if (runKey && !stream && message?.status === "running" && !message.project_id) startStream();
    } catch (_) { disconnected(); }
    finally { polling = false; }
  }
  let pollTimer;
  async function schedule() {
    clearTimeout(pollTimer);
    await poll();
    clearTimeout(pollTimer);
    const watching = liveStatus(state?.status) || projectId || projectSnapshot?.status === "running";
    pollTimer = setTimeout(schedule, document.hidden ? 10000 : watching ? 1000 : 3000);
  }
  document.addEventListener("visibilitychange", schedule);
  pollTimer = setTimeout(schedule, 1000);
})();
