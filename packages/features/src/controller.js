import {changeRun} from "./RunControl"
import {configure,setEndpoint,toggle,enabled,wasEnabled} from "./Providers"
import {panel,offline,runConfig,runProgress,inspectorOpen} from './workspaceState'
import {activity} from './Activity'
import {Harness} from '@overbuilt/sdk'
import {flushSync} from 'react-dom'
import {recent,chat} from './Conversation'
import {setupViews, displayChanges} from "./closedViews"
import {diffTree} from "./diffTree"
import {draftLibrary} from "./draftLibrary"
import {attachmentTools} from "./attachments"
import {promptEditor} from "./promptEditor"
import {queueTools} from "./queueTools"
import {checkSpend,showSpend} from "./spend"
import {branchPicker} from "./branchPicker"
import {contextBudget} from "./contextBudget"
import {alertsEnabled,toggleAlerts} from "./notifications"
export function startWorkspace() {
  "use strict";
  const $ = id => document.getElementById(id);
  const el = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = text; if (cls) n.className = cls; return n; };
  const prefs = window.Lintel.values;
  const params = new URLSearchParams(location.search);
  const logs = location.pathname === "/logs";
  if (logs) document.title = "Logs · Lintel";
  let projectId = logs ? params.get("project") : null, projectGeneration = "", polling = false;
  let sid = params.get("session"), state, token, sessions = [], projects = [], skills = [], draft = [], requestId, stream;
  let runKey, offset = 0, events = [], identities = new Set(), active = new Map(), phase = "idle";
  let visible = 150, follow = true, busy = false, version = "", attached = 0;
  let projectsUpdated = 0, sidebarVersion = "";
  let streamEpoch = 0, lastActivity = Date.now(), lastPlace = "board", options;
  let watchingId, projectSnapshot, projectVersion = "", maker = "", streamLost = false, lastMood = "sleep";
  let completedCalls = [], trailVersion = "";
  const liveStatus = status => ["running", "queued", "pausing", "stopping"].includes(status);
  const defaults = {provider: "claude-code", model: "", approval: "interactive", mode: "task", budget: null, skills: [], plan: "", base_url: ""};
  let savedOptions;
  try { savedOptions = JSON.parse(localStorage.getItem("lintel.workspace.options") || "{}"); options = {...defaults, ...savedOptions}; } catch (_) { options = {...defaults}; }
  let runtime = {execution:"docker", approval:"interactive"};
  const uid = () => crypto.randomUUID().replaceAll("-", "");
  function notice(text) { $("notice").hidden = !text; $("notice").textContent = text || ""; }
  const client = new Harness();
  const api = (path,body) => client.request(path,body,token);
  const route = suffix => "/api/workspace/" + sid + (suffix || "");
  function handle(fn) {
    return async event => {
      const dialog = event?.target?.closest?.("dialog");
      const box = dialog?.querySelector("[data-form-error]");
      if (box) box.hidden = true;
      try { await fn(event); }
      catch (error) {
        if (!box || !dialog.open) return notice(error.message);
        box.textContent = error.message;
        box.hidden = false;
      }
    };
  }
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
  async function saveDraft() { await library.save(sid||"new",{text: $("prompt").value, attachments: draft.slice(), requestId}); }
  async function restoreDraft() {
    const session = sid, input = $("prompt"), before = input.value, request = requestId;
    const saved = await draftStore().catch(() => null);
    // A late IndexedDB read must not replace typing or a newer session.
    if (sid !== session || request !== requestId || input.value !== before) return;
    library.remember(session||"new",saved);
    input.value = saved?.text || "";
    syncPrompt();
    draft = saved?.attachments || [];
    requestId = saved?.requestId || uid();
    drawAttachments();
  }
  const attachments=attachmentTools({el,handle,notice,get:()=>({sid,draft}),
    commit:async()=>{requestId=uid();drawAttachments();await saveDraft();}});
  function drawAttachments(){attachments.draw();budget.update();}
  async function addFiles(files) {
    attached++;
    try {await attachments.add(files);} finally {attached--;}
  }
  // Row actions from the sidebar menu; the list is refreshed right after each one.
  const act = (id, action, value) => handle(async () => {
    const path = "/api/workspace/" + encodeURIComponent(id) + "/";
    if (action === "rename") await api(path + "update", {title: value});
    else if (action === "snooze") await api(path + "update", {snoozed_until: value});
    else if (action === "pin") await api(path + "update", {pinned: value});
    else if (action === "stop") await api(path + "stop", {});
    else if (action === "control") await changeRun(value, token);
    else if (action === "delete") {
      await api(path + "delete", {});
      if (id === sid) { location.href = "/workspace"; return; }
    }
    const list = await api("/api/workspace");
    lastList = Date.now(); sessions = list.sessions; token = list.token; sidebar();
    if (id === sid) await refresh();
  })();
  function sidebar() {
    if (modal.open) redrawReviews();
    const signature = JSON.stringify([sid, sessions, searchFailed, projects.map(item => [item.id, item.name, item.workspace,item.status, !!item.asking, item.passed, item.milestones,item.branch,item.task_ids])]);
    if (signature === sidebarVersion) return;
    document.body.dataset.activeSession = logs ? "" : sid || "";
    window.dispatchEvent(new CustomEvent("lintel-sessions",{detail:sessions}));
    if ($("switch-dialog").open) switchResults();
    sidebarVersion = signature;
    recent.publish({sessions,projects:projects.slice(0,prefs.recent),sid,projectId,choose:id=>handle(()=>choose(id))(),act});
  }
  let searchFailed = false;
  async function refreshProjects() {
    projectsUpdated = Date.now();
    let value;
    try {
      value = await api("/api/projects");
      searchFailed = false;
    } catch (error) {
      searchFailed = true;
      if ($("switch-dialog").open) switchResults();
      throw error;
    }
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
    if (panel.current() !== "workspace") setView("workspace");
    $("diff-tree").replaceChildren();
    displayChanges("Select Changes to inspect this conversation.");
    await refresh(); sidebar();
  }
  const modal = el("dialog", null, "runtime-sheet");
  modal.setAttribute("aria-labelledby","runtime-heading");
  document.body.append(modal);
  function sheet(id, title) {
    if (modal.open) modal.close();
    modal.dataset.key = id;
    const heading = el("h2", title);
    heading.id = "runtime-heading";
    modal.replaceChildren(heading);
    modal.showModal();
  }
  const reviewPrefs = key => {
    try { return localStorage.getItem("lintel.review." + key); } catch { return null; }
  };
  function rememberReview(key, value) {
    try { localStorage.setItem("lintel.review." + key, value); } catch { notice("Review preferences unavailable."); }
  }
  let undoReview = null;
  function reviewQueue(local = false) {
    return sessions.filter(s => s.status === "Approval needed" &&
      (!local || s.workspace === state?.workspace))
      .sort((a,b) => (a.asked_at ?? a.updated) - (b.asked_at ?? b.updated) || a.id.localeCompare(b.id));
  }
  async function openReview(id, automatic = false) {
    const from = sid;
    const latest = await api("/api/workspace");
    if (sid !== from) return;
    sessions = latest.sessions;
    sidebar();
    if (automatic && ($("prompt").value || draft.length || attached || modal.open)) return;
    if (!reviewQueue().some(s => s.id === id)) {
      notice("That request is no longer waiting.");
      return;
    }
    modal.close();
    delete modal.dataset.key;
    await choose(id);
    undoReview = automatic ? from : null;
    redrawReviews();
  }
  function reviewCommands() {
    const queue = reviewQueue();
    const resume = queue.find(item => item.id === reviewPrefs("cursor"));
    const cursor = resume ? [["resume-review", `Resume reviews · ${resume.title}`, () => openReview(resume.id)]] : [];
    if (!queue.length) return [];
    const local = reviewQueue(true);
    const jump = (id, label, items) => [id, `${label} (${items.length}) · ${items[0].title}`,
      () => openReview(items[0].id)];
    return [...cursor, jump("oldest", "Oldest approval", queue),
      ...(local.length ? [jump("local-review", "Project approval", local)] : [])];
  }
  function approval(q, endpoint, target) {
    if (!q || (modal.dataset.key === q.id && modal.dataset.scope===q.text && modal.dataset.stamp===(q.stamp||""))) return;
    rememberReview("cursor", sid);
    sheet(q.id, q.kind === "approve" ? "Approve this action?" : "Review checkpoint");
    modal.dataset.scope=q.text;
    modal.dataset.stamp=q.stamp||"";
    const area = el("pre", q.text);
    const error = el("p");
    modal.append(el("p", (target === "docker" ? "Docker" : target === "local" ? "Local" : "Build") +
      " · " + $("title").textContent), area, error);
    if (!q.whole) error.textContent = "Part of the request is hidden. You can only decline here.";
    const reason=el("textarea");
    if(endpoint.startsWith("/api/workspace/")){
      const run=state.messages.find(m=>m.id===state.current);
      modal.insertBefore(el("p",`Task: ${run?.text.slice(0,100)||state.title} · Worktree: ${state.workspace}`),area);
      const previous=state.approvals?.findLast(item=>item.decision==="Approved");
      if(previous){
        const details=el("details");
        details.append(el("summary",previous.scope===q.text?"Same as previous approval":"Changed since previous approval"),el("code",previous.scope));
        modal.append(details);
      }
      const wait=el("p");
      const tick=()=>{
        if(!wait.isConnected||!modal.open)return;
        const now=Date.now()/1000;
        wait.textContent=`Waiting ${Math.max(0,Math.floor(now-(q.t||now)))}s · Execution ${Math.max(0,Math.floor((q.t||now)-(run?.started||q.t||now)-(run?.approval_wait||0)))}s · One invocation only`;
        setTimeout(tick,1000);
      };
      modal.append(wait);tick();
      if(run){
        const link=el("a","View transcript before request");
        link.href=`/workspace?session=${sid}&turn=${run.id}&transcript=1`;
        link.onclick=e=>{e.preventDefault();inspectTranscript(run.id);};
        modal.append(link);
      }
      reason.placeholder="Reason for declining (optional)";reason.maxLength=300;
      reason.setAttribute("aria-label","Reason for declining");
      modal.append(reason);
    }
    const actions = el("div", null, "runtime-actions");
    for (const yes of [false,true]) {
      const b = el("button", yes ? "Allow once" : "Decline", yes ? "primary" : "");
      b.disabled = yes && !q.whole;
      b.onclick = async () => {
        const from = sid;
        for (const control of modal.querySelectorAll("button")) control.disabled = true;
        try {
          await api(endpoint,{id:q.id, yes,...(q.stamp?{stamp:q.stamp,reason:yes?"":reason.value}:{})});
          if (modal.dataset.key !== q.id || sid !== from || modal.dataset.scope!==q.text) return;
          modal.close();
          await refresh();
          if (reviewPrefs("auto") === "yes" && from === sid) {
            const next = reviewQueue(reviewPrefs("local") === "yes").find(s => s.id !== from && reviewPrefs("mute."+s.id) !== "yes");
            if (next) await openReview(next.id, true);
          }
        } catch (e) {
          if (!modal.open) return notice(e.message);
          error.textContent = e.message;
          for (const control of modal.querySelectorAll("button")) control.disabled = false;
          actions.lastElementChild.disabled = !q.whole;
        }
      };
      actions.append(b);
    }
    const navigation = el("div", null, "runtime-actions");
    const controls = el("div", null, "review-options");
    for (const [key, label] of [["auto", "Auto-advance"], ["mute."+sid, "Skip this chat on auto-advance"], ["local", "Only this repository"]]) {
      const option = el("label");
      const input = el("input");
      input.type = "checkbox";
      input.checked = reviewPrefs(key) === "yes";
      input.onchange = () => {
        rememberReview(key, input.checked ? "yes" : "no");
        drawQueue();
      };
      option.append(input, " " + label);
      controls.append(option);
    }
    function drawQueue() {
      const queue = reviewQueue(reviewPrefs("local") === "yes");
      const signature = JSON.stringify([sid, undoReview, queue.map(s => [s.id, s.title])]);
      if (navigation.dataset.queue === signature) return;
      navigation.dataset.queue = signature;
      const index = queue.findIndex(s => s.id === sid);
      navigation.replaceChildren();
      if (undoReview) {
        const undo = el("button", "Undo navigation");
        undo.onclick = handle(async () => {
          const previous = undoReview;
          undoReview = null;
          modal.close();
          await choose(previous);
        });
        navigation.append(undo);
      }
      if (index < 0 || queue.length < 2) return;
      for (const [label, delta] of [["Previous", -1], ["Next", 1]]) {
        const item = queue[(index + delta + queue.length) % queue.length];
        const button = el("button", `${label}${delta > 0 ? ` (${queue.length - 1} more)` : ""} · ${item.title}`);
        button.onclick = handle(() => openReview(item.id));
        navigation.append(button);
      }
    }
    drawQueue();
    redrawReviews = drawQueue;
    modal.append(controls, navigation, actions);
    modal.oncancel = event => event.preventDefault();
  }
  let redrawReviews = () => {};
  function inspectTranscript(id){
    const dialog=el("dialog",null,"runtime-sheet");
    const close=el("button","Back to approval");close.onclick=()=>dialog.close();
    dialog.append(el("h2","Conversation before approval"),close);
    for(const message of state.messages){
      dialog.append(el("strong",message.role),el("pre",message.text));
      if(message.id===id)break;
    }
    dialog.onclose=()=>dialog.remove();
    document.body.append(dialog);dialog.showModal();dialog.scrollTop=dialog.scrollHeight;
  }
  function renderSession(next) {
    if (state?.id !== next.id || !next.preview) pinMode(false);
    $("preview-pin").disabled = !next.preview;
    state = next;
    budget.update();
    window.dispatchEvent(new Event("lintel-queue"));
    const decisions=$("approval-history");
    const records=next.approvals||[];
    if(decisions.dataset.version!==JSON.stringify([next.id,records])){
      decisions.dataset.version=JSON.stringify([next.id,records]);
      decisions.hidden=!records.length;
      decisions.replaceChildren(el("summary",`Approval history (${records.length})`));
      for(const row of records.slice().reverse()){
        const detail=el("details");
        detail.append(el("summary",[row.decision,row.wait!=null?`${row.wait}s waiting`:"",row.reason].filter(Boolean).join(" · ")),el("code",row.scope));
        decisions.append(detail);
      }
    }
    $("title").textContent = next.title; $("workspace-path").textContent = next.workspace;
    document.querySelector('[data-nav="logs"]').href = "/logs?session=" + sid;
    document.querySelector('[data-nav="workspace"]').href = "/workspace?session=" + sid;
    $("logs-link").href = "/logs?session=" + sid; $("back-workspace").href = "/workspace?session=" + sid;
    $("stop").hidden = !["running", "queued", "pausing", "stopping"].includes(next.status);
    $("send-label").textContent = $("stop").hidden ? "Send" : "Queue";
    if (!streamLost) $("run-status").textContent = next.status;
    if (next.error) notice(next.error);
    const running = next.messages.find(m=>m.id === next.current);
    const listed = sessions.find(s => s.id === next.id);
    if (listed) listed.control = next.control;
    if (listed && (!liveStatus(next.status) || !running?.project_id)) {
      listed.status = next.asking ? "Approval needed" : next.status;
      sidebar();
    }
    if (next.asking) approval(next.asking, route("/answer"), running?.options?.execution);
    else if (modal.open && modal.dataset.key !== "docker" && (!running?.project_id || !liveStatus(next.status))) modal.close();
    if (next.status === "detached") notice("This run is active in another Workspace. You can answer pending approvals here.");
    if (next.status === "interrupted") notice("The server restarted during a run. An earlier process may still be working; inspect its console before starting another run.");
    if (next.queue.length && !next.control && !liveStatus(next.status)) {
      notice("Queued messages are paused. Inspect the last run before resuming.");
      const resume = el("button", "Resume queue"); resume.onclick = handle(async () => { await api(route("/resume"), {}); notice(""); await refresh(); }); $("notice").append(" ", resume);
    }
    const signature = JSON.stringify([next.messages, next.control]);
    if (signature !== version) {
      version = signature;
      const nearBottom = $("messages").scrollHeight - $("messages").scrollTop - $("messages").clientHeight < 100;
      const field=$("prompt"), anchor=document.activeElement===field?[field.selectionStart,field.selectionEnd,field.selectionDirection,field.scrollTop]:null;
      flushSync(()=>chat.publish({control:next.control, token, refresh:async () => {
        if (sid === next.id) { notice(""); await refresh(); }
      },workspace:next.workspace,deliveryId:next.delivery_id,messages:next.messages,markdown:prefs.markdown,sid,copy:text=>handle(()=>copy(text))(),
        preview: async (run,action) => {
          if (sid !== next.id) return;
          if (action !== "show") await api(route("/app-preview"), {run,action});
          if (sid !== next.id) return;
          if (action !== "stop") {
            inspectorOpen.publish(true);
            setView("preview");
          }
          await refresh();
        },
        retryFinal: async run => {
          if (sid !== next.id) return;
          await api(route("/retry-final"), {run,request_id:uid()});
          if (sid === next.id) await refresh();
        },
        feedback: async (run,prompt) => {
          if (sid !== next.id) return;
          await api(route("/feedback"), {run,prompt,request_id:uid()});
          if (sid === next.id) await refresh();
        }
      }));
      if (nearBottom || next.messages.length < 3) $("messages").scrollTop = $("messages").scrollHeight;
      if(anchor&&document.activeElement===field&&!editor.composing()){
        if(field.selectionStart!==anchor[0]||field.selectionEnd!==anchor[1])field.setSelectionRange(...anchor.slice(0,3));
        field.scrollTop=anchor[3];
      }
      const old = $("log-run").value;
      $("log-run").replaceChildren(...next.messages.filter(m => m.role === "user").map(m => { const option = el("option", new Date(m.time * 1000).toLocaleTimeString() + " · " + m.text.slice(0, 65)); option.value = m.id; return option; }));
      $("log-run").value = next.messages.some(m => m.role === "user" && m.id === old) ? old : next.current || next.messages.findLast(m => m.role === "user")?.id || "";
    }
    const userRuns = next.messages.filter(m => m.role === "user");
    const known = userRuns.filter(m => m.result?.cost_usd != null);
    const total = known.reduce((sum, m) => sum + m.result.cost_usd, 0);
    const missing = userRuns.some(m => !["queued", "running", "cancelled"].includes(m.status) && (!m.result || m.result.cost_complete === false || m.result.cost_usd == null));
    $("spend").hidden=false;
    $("spend").textContent = known.length ? "$" + total.toFixed(4) + " recorded estimate" + (missing ? " · incomplete" : "") : "Spend";
    $("spend").onclick=handle(async()=>{
      const current=sid;
      const data=await api(route("/spend"));
      if(current===sid)showSpend(el,state,options,data);
    });
    $("spend").title = "API-equivalent estimate. Subscription cost is not an invoice. Running work may not be included yet.";
    if (document.activeElement !== $("preview-url")) $("preview-url").value = next.preview || "";
    if (!logs && (next.preview || "") !== ($("preview-frame").getAttribute("src") || "")) {
      if (next.preview) openPreview(next.preview);
      else {
        $("preview-frame").removeAttribute("src"); $("preview-external").removeAttribute("href");
        $("preview-status").textContent = "No address selected";
      }
    }
    const app = next.messages.at(-1)?.delivery?.preview;
    const managed = ["starting","reconnecting","stopping","ready"].includes(app?.state);
    $("preview-panel").dataset.managed = String(managed);
    if (app?.state === "stopping") $("preview-status").textContent = "Stopping…";
    else if (app?.state === "ready") $("preview-status").textContent = "Live · " + new URL(app.url).host;
    else if (app?.state === "starting") $("preview-status").textContent = "Starting in Docker…";
    else if (app?.state === "reconnecting") $("preview-status").textContent = "Reconnecting…";
    else if (app?.state === "error") $("preview-status").textContent = "Preview unavailable";
    else if (!next.preview) $("preview-status").textContent = "No address selected";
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
  }
  function logState(key, message) {
    $("log-empty").hidden = !!key;
    $("log-empty").textContent = key ? "" : message;
    for (const selector of [".log-tools", "#log-scope", "#console-panel"]) document.querySelector(selector).hidden = !key;
  }
  function resetRun() {
    livePrompt("");
    $("console").textContent = ""; $("log-download").hidden = true; $("more-logs").hidden = true;
    $("log-scope").textContent = "Each recorded event appears once. Repeated calls stay separate.";
    projectSnapshot = null; projectVersion = ""; maker = ""; streamLost = false;
    $("watching").hidden = true; $("progress-strip").hidden = true; $("feed-title").textContent = "Activity"; $("follow").hidden = false;
    lastActivity = Date.now(); completedCalls = []; drawTrail();
    streamEpoch++; if (stream) stream.close(); stream = null; runKey = null; offset = 0; events = []; identities = new Set(); active.clear(); phase = "idle"; visible = 150;
    activity.publish({rows:[]}); $("project-link").hidden = true;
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
      offline.publish(null);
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
      activity.publish({project:pid});
      return;
    }
    const path = "/logs?project=" + encodeURIComponent(pid);
    document.querySelector('[data-nav="logs"]').href = path;
    $("logs-link").href = path;
    projectSnapshot = project;
    const session = sessions.find(s => s.id === sid);
    if (session && state && !watchingId) {
      session.status = project.asking ? "Approval needed" : state.status;
      sidebar();
    }
    if (project.asking) approval(project.asking, "/api/projects/" + encodeURIComponent(pid) + "/answer",
      state?.messages.find(m=>m.id === runKey)?.options?.execution);
    else if (modal.open && modal.dataset.key !== "docker") modal.close();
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
      activity.publish({stones});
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
    if (!key) { resetRun(); return; }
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
    if (!target || panel.current() !== "workspace" || logs) return;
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
    $("role-label").hidden = !running;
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
    offline.publish("Connection lost. Retrying…");
    showActivity("Offline");
    livePrompt("Connection lost · reconnecting");
    $("activity-title").textContent = "Waiting for a connection";
    $("activity-label").textContent = "Activity paused";
    $("activity-detail").textContent = "The run may still be working.";
  }
  function livePrompt(text) {
    runProgress.publish(text);
  }
  function drawWorker() {
    if (logs || streamLost) return;
    const project = projectSnapshot;
    const message = state?.messages.find(m => m.id === runKey);
    if (!project && message?.project_id) {
      showActivity(state.status);
      livePrompt(state.runtime_status || (liveStatus(state.status) ? "Opening project…" : ""));
      return;
    }
    const status = state?.control ? state.status : project?.status || state?.status || "Idle";
    const running = liveStatus(status);
    const agent = running && project?.agents?.[0];
    const current = running && active.values().next().value;
    const action = current && actions[station(current)];
    const last = events.at(-1);
    showActivity(status, agent, current);
    const title = agent?.title || (project && HW.projectName(project));
    $("activity-title").textContent = title || action || (running ? "Working on your task" : state ? "Task overview" : "Ready when you are");
    const label = action || (running ? (agent?.doing?.state === "thinking" || phase === "thinking" ? "Waiting for the model" : "Waiting for the next event") : "No active tools");
    const target = message?.options?.execution === "docker" ? "Docker" : "Local";
    const progress = project?.asking || state?.asking ? "Waiting for approval" :
      state?.runtime_status || (running ? (current ? describe(current) : label) : "");
    if (!busy) livePrompt(progress && (message ? target + " · " + progress : progress));
    $("activity-label").textContent = current && !project ? current.name : label;
    $("activity-detail").textContent = current ? String(describe(current)).slice(0, 220)
      : agent?.doing?.state === "tool" ? "Last requested · " + describe(agent.doing)
      : project ? agent?.checks?.[0] || "Open the workshop for checks and review findings."
      : running ? "Last update " + Math.max(0, Math.floor((Date.now() - lastActivity) / 1000)) + "s ago"
      : last ? "Last event · " + last.type.replaceAll("_", " ") : "Tool activity will appear here.";
  }
  // Keys follow each recorded occurrence even when two events have identical text.
  const eventKeys = new WeakMap();
  let nextEventKey = 0;
  function filtered() {
    const query = logs && $("log-filter").value.toLowerCase();
    return query ? events.filter(e => JSON.stringify(e).toLowerCase().includes(query)) : events;
  }
  function drawEvents() {
    const target = logs ? $("full-log") : $("activity");
    const list = filtered();
    const rows = list.slice(logs ? -visible : -100).map(record => {
      if (!eventKeys.has(record)) eventKeys.set(record, ++nextEventKey);
      return {record, key:eventKeys.get(record), description:String(describe(record)).slice(0,180)};
    });
    flushSync(()=>activity.publish({rows}));
    if (!logs && follow) target.scrollTop = target.scrollHeight;
    if (logs) {
      $("more-logs").hidden = list.length <= visible;
      $("more-logs").textContent = "Show earlier events (" + Math.max(0, list.length - visible) + ")";
    }
  }
  function openPreview(url) {
    pinMode(false);
    $("preview-pin").disabled = false;
    $("preview-frame").src = url; $("preview-external").href = url;
    $("preview-status").textContent = "Preview requested · " + new URL(url).host;
  }
  function pinMode(active) {
    $("preview-target").hidden = !active;
    $("preview-pin").setAttribute("aria-pressed", String(active));
    $("preview-pin").textContent = active ? "Cancel selection" : "Point to change";
    $("pin-hint").textContent = active ? "Click the area to describe in chat. Esc cancels." : "";
    if (active && matchMedia("(max-width:700px)").matches) $("preview-pin").scrollIntoView({block:"start"});
  }
  $("preview-pin").onclick = () => pinMode($("preview-target").hidden);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") pinMode(false);
  });
  $("preview-target").onclick = event => {
    const frame = $("preview-frame");
    pinMode(false);
    if (!frame.getAttribute("src")) return;
    const box = frame.getBoundingClientRect();
    const x = Math.round(event.detail ? event.clientX - box.left - frame.clientLeft : frame.clientWidth / 2);
    const y = Math.round(event.detail ? event.clientY - box.top - frame.clientTop : frame.clientHeight / 2);
    const url = new URL(frame.src), session = sid;
    const viewport = `${frame.clientWidth}×${frame.clientHeight}`;
    const channel = new MessageChannel();
    const finish = (selector = "") => {
      clearTimeout(timeout);
      channel.port1.close();
      if (sid !== session || frame.src !== url.href) return;
      const input = $("prompt");
      input.value += (input.value ? "\n" : "") + `Preview ${url.origin}${url.pathname} · ${viewport} · (${x}, ${y}) from top left${selector ? " · " + selector : ""}: `;
      input.dispatchEvent(new Event("input", {bubbles:true}));
      setView("workspace");
      input.focus();
    };
    const timeout = setTimeout(finish, 250);
    channel.port1.onmessage = ({data}) => finish(typeof data === "string" && /^[\w.:()> -]{1,400}$/.test(data) ? data : "");
    frame.contentWindow.postMessage({type:"lintel:point",x,y}, url.origin, [channel.port2]);
  };
  let diffRequest=0;
  async function changes() {
    if (!sid) return;
    const id = sid;
    const request=++diffRequest;
    $("diff-tree").replaceChildren();
    $("changes-output").textContent = "Reading changes…";
    const result = await api(route("/changes"));
    if (sid === id && request===diffRequest)
      diffTree(result, path=>api(route("/changes?file="+encodeURIComponent(path))),copy);
  }
  function setView(name) {
    flushSync(() => panel.publish(name));
    if (name === "changes") changes().catch(error => notice(error.message));
    if (name === "workspace") drawWorker();
  }
  const budget=contextBudget({el,handle,api,get:()=>({state,options,draft}),input:$("prompt"),meter:$("context-meter"),
    commit:async()=>{requestId=uid();drawAttachments();await saveDraft();}});
  function runSummary() {
    budget.update();
    const project = options.mode === "project";
    const parts = [project ? "Project" : "Task", options.model, options.budget ? "$" + options.budget + " limit" : "No budget limit"];
    if (project && options.plan) parts.push(options.plan);
    if (options.visual_review) parts.push("Visual review");
    if (options.learn_from) parts.push("Reuse checks");
    if (options.clear_brief) parts.push("Replace brief");
    if (options.approval === "auto") parts.push("Auto-approval");
    const model = String(options.model || "Choose model").replace(/^claude-(opus|sonnet|haiku|fable)-(\d+)-(\d+)$/i,
      (_, family, major, minor) => family[0].toUpperCase() + family.slice(1) + " " + major + "." + minor);
    runConfig.publish({model, provider:options.provider,id:options.model,effort:options.effort||"high",
      select: (provider, model, effort) => {
        if (provider !== options.provider) options.base_url = "";
        Object.assign(options, {provider,model,effort});
        requestId = uid();
        saveOptions();
        runSummary();
        saveDraft().catch(()=>notice("Draft storage unavailable."));
      },
      advanced: provider => {
        optionsForm();
        if (provider && provider !== options.provider) {
          $("provider").value = provider;
          $("model").value = "";
          $("endpoint").value = "";
          $("provider").onchange();
        }
        $("options-dialog").showModal();
        document.querySelector(".option-body").scrollTop = 0;
      },
      execution: options.execution === "local" ? "Local" : "Docker",
      summary: parts.join(" · "),
      details: parts.filter((_, i) => i === 0 ? project : i === 2 ? !!options.budget : i > 2).join(" · "),
      access: options.approval === "auto" ? "Full access" : options.approval === "interactive" ? "Ask first" : "Restricted"});

  }
  function saveOptions() {
    const saved = {...options, runtimeDefaults:runtime};
    for (const key of ["learn_from","review_rounds","clear_brief","visual_review"]) delete saved[key];
    try { localStorage.setItem("lintel.workspace.options", JSON.stringify(saved)); }
    catch { notice("Run options apply to this page only."); }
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
  $("execution").onchange = () => {
    $("approval").value = $("execution").value === runtime.execution ? runtime.approval : "interactive";
  };
  function optionsForm() {
    $("options-error").hidden = true;
    $("parallel-tools").hidden = !sid;
    $("parallel-tools").open = false;
    $("parallel-plan").value = "";
    $("parallel-status").textContent = "";
    const memory = $("project-memory");
    $("memory-label").hidden = !sid || state?.id !== sid;
    memory.dataset.session = sid || "";
    memory.value = memory.defaultValue = state?.memory || "";
    for (const [id, key] of [["execution", "execution"], ["provider", "provider"], ["model", "model"], ["approval", "approval"], ["mode", "mode"], ["budget", "budget"], ["plan-file", "plan"], ["endpoint", "base_url"]]) $(id).value = options[key] ?? "";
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
  let picker;
  const closedViews = setupViews(()=>sid,()=>sessions,setView,notice);
  const library=draftLibrary({db,el,handle,api,notice,
    context:()=>({sid:sid||"new",sessions,text:$("prompt").value,attachments:draft.slice(),model:options.model,effort:options.effort||"high"}),
    apply:async(text,files)=>{
      $("prompt").value=text;draft=files;requestId=uid();
      syncPrompt();drawAttachments();await saveDraft();
    }
  });
  const editor=promptEditor({input:$("prompt"),form:$("composer"),tools:$("prompt-tools"),el,workspace:()=>state?.workspace,prefs});
  const showQueue=queueTools({el,handle,api,current:()=>state,refresh});
  const bases=branchPicker({el,api,$});
  function commands() {
    return [
      ...reviewCommands(),
      ...editor.commands(),
      ["ship","Deliver from a brief",() => {
        if (!sid || state?.id !== sid) return openPicker("ship");
        $("ship-form").reset();
        $("ship-form").dataset.session = sid;
        $("ship-form").dataset.request = uid();
        delete $("ship-form").dataset.retry;
        const previous=state.messages.findLast(m=>m.shipping);
        $("setup-retry").hidden=!previous?.setup_failed;
        $("setup-retry").onclick=()=>{
          $("ship-form").dataset.retry=state.delivery_id;
          $("ship-brief").value=previous.text;
          $("ship-check").value=previous.shipping.check;
          $("ship-cost").value=previous.options.budget;
          $("setup-fields").open=true;
          $("setup-retry").hidden=true;
          $("ship-title").textContent="Retry setup · saved plan";
          for(const [key,value] of Object.entries(previous.shipping.setup||{})){
            if(key==="submodules")$("setup-modules").checked=value;
            else if($("setup-"+key))$("setup-"+key).value=value;
          }
        };
        $("ship-title").textContent="Deliver from a brief";
        $("ship-context").title = state.workspace;
        $("ship-context").textContent = `${state.workspace.split("/").pop()} · ${options.model}`;
        $("ship-error").textContent = "";
        $("ship-brief").value = $("prompt").value;
        $("ship-cost").value = options.budget || "";
        $("ship-dialog").showModal();
        bases.load();
      }],
      ["new","New conversation",() => $("new-session").click()],
      ["reference","Link a conversation",() => $("link-thread").click()],
      ["closed","Recently closed views",closedViews.show],
      ["drafts","Draft library · stash or restore",library.show],
      ["queue","Manage queued work",showQueue],
      ["context","Context budget and pinned instructions",budget.show],
      ["alerts","Notification center and quiet hours",()=> $("alert-center").showModal()],
      ["privacy", (reviewPrefs("preview-privacy")==="yes"?"Show":"Hide")+" thread snippets for screen sharing",()=>{
        const hide = reviewPrefs("preview-privacy")!=="yes";
        rememberReview("preview-privacy",hide?"yes":"no");
        if(hide && reviewPrefs("preview-privacy")!=="yes")return;
        window.dispatchEvent(new Event("lintel-privacy"));
        notice(hide?"Thread snippets hidden.":"Thread snippets visible.");
      }],
      ["plan","Plan and launch a build",() => $("add-project").click()],
      ["parallel","Start parallel builds",() => {
        if (!sid || state?.id !== sid) return openPicker("parallel");
        $("options-button").click();
        $("mode").value = "project";
        $("mode").onchange();
        $("parallel-tools").open = true;
        $("plan-file").focus();
      }],
      ["model","Switch model",() => $("model-trigger").click()],
      ["options","Run options",() => $("options-button").click()],
      ["preview","Open live preview",() => { inspectorOpen.publish(true); setView("preview"); }],
      ["changes","Inspect changes",() => { inspectorOpen.publish(true); setView("changes"); }],
      ["notifications", (alertsEnabled() ? "Disable" : "Enable") + " build notifications", async () => {
        const on = await toggleAlerts();
        notice(on ? "Build alerts enabled while Lintel is open." : "Build alerts disabled.");
      }],
      ["builds","Mission Control",() => location.assign("/")],
      ["settings","Open settings",() => $("open-settings").click()],
    ];
  }
  $("ship-form").onsubmit = async event => {
    event.preventDefault();
    const form = $("ship-form"), button = $("ship-start"), id = form.dataset.session;
    if (button.disabled || id !== sid) return;
    button.disabled = true;
    let blocked=false;
    const fields=$("delivery-base");
    fields.disabled=true;
    try {
      await api(route("/ship"), {
        ...bases.selection(),
        retry_setup:form.dataset.retry,
        request_id:form.dataset.request, prompt:$("ship-brief").value,
        check:$("ship-check").value, economy:$("ship-economy").value.trim(),
        confirmed:$("ship-confirm").checked,
        options:{mode:"task",execution:"local",approval:"auto",budget:Number($("ship-cost").value),
          provider:options.provider, model:options.model, base_url:options.base_url}
      });
      $("ship-dialog").close();
      if (id === sid) await refresh();
    } catch (error) {
      blocked=bases.blocked(error.message);
      if(!blocked)$("ship-error").textContent = error.message;
    } finally { fields.disabled=false;button.disabled=blocked; }
  };
  function switchResults() {
    const query = $("switch-query").value.trim().toLowerCase();
    const list = $("switch-results");
    const focus = list.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    const rows = [], exact = [], items = [];
    const aliases = {ship:"ship deliver delivery",new:"chat",reference:"link thread",builds:"builds",
      plan:"planner",settings:"preferences",model:"provider",preview:"browser",changes:"diff git"};
    const key = "lintel.commands."+ (state?.workspace || "global");
    let history = [];
    try {
      const parsed=JSON.parse(localStorage.getItem(key)||"[]");
      if(Array.isArray(parsed))history=parsed;
    } catch { /* Optional history */ }
    const rank=id=>history.includes(id)?history.indexOf(id):10;
    const branch=projects.find(p=>p.workspace===state?.workspace)?.branch;
    const bind=(row,id,detail)=>{
      row.dataset.key=id;
      row.onfocus=()=>{$("switch-target").textContent=detail||"";};
    };
    function highlight(text) {
      const label=el("span");
      const at=text.toLowerCase().indexOf(query);
      if(!query||at<0)label.textContent=text;
      else label.append(text.slice(0,at),el("mark",text.slice(at,at+query.length)),text.slice(at+query.length));
      return label;
    }
    for (const [id,title,action] of commands().sort((a,b)=>rank(a[0])-rank(b[0]))) {
      if (!(title+" "+(aliases[id]||"")).toLowerCase().includes(query)) continue;
      const row = el("button");
      const reason = id==="reference"&&!sessions.some(s=>s.id!==sid)?"Start another conversation":
        ["changes","preview"].includes(id)&&!sid?"Choose a conversation":"";
      row.disabled=!!reason;
      bind(row,"command:"+id,["ship","changes","preview","parallel","plan"].includes(id)?
        [state?.workspace,branch&&`Branch: ${branch}`].filter(Boolean).join(" · "):"");
      row.append(highlight(title),el("small",reason||(history.includes(id)?"Recent":"Command")));
      row.onclick = handle(async () => {
        try {localStorage.setItem(key,JSON.stringify([id,...history.filter(v=>v!==id)].slice(0,6)));} catch {}
        $("switch-dialog").close();
        if (logs && !["settings","builds"].includes(id)) {
          location.assign("/workspace?command=" + id + (sid ? "&session=" + encodeURIComponent(sid) : ""));
        } else await action();
      });
      rows.push(row);
    }
    const ordered = [...sessions].sort((a,b) => Number(!!b.failed_delivery) - Number(!!a.failed_delivery));
    for (const item of [...ordered, ...projects]) {
      const conversation = item.title != null;
      const title = conversation ? item.title : HW.projectName(item);
      const type = conversation ? "Conversation" : "Project";
      const task = query && item.task_ids?.find((id,i)=>id.toLowerCase()===query||
        `${String(i+1).padStart(2,"0")}-${id.toLowerCase()}`===query);
      const direct = query && (task||item.id.toLowerCase()===query);
      const path = item.workspace||"";
      if (!direct&&![title, item.name, type, path,item.id,item.branch,...(item.task_ids||[])].join(" ").toLowerCase().includes(query)) continue;
      const row = el("button");
      const label=highlight(title);
      if(query&&path.toLowerCase().includes(query))label.append(el("br"),highlight(path));
      bind(row,type+":"+item.id,[path,item.branch&&`Branch: ${item.branch}`].filter(Boolean).join(" · "));
      row.append(label,el("small",(task||type)+" · "+item.status));
      row.title = path;
      row.onclick = handle(async () => {
        $("switch-dialog").close();
        if (conversation) await choose(item.id);
        else location.href = (logs ? "/logs?project=" : "/p/") + encodeURIComponent(item.id);
      });
      (direct?exact:items).push(row);
    }
    const count=rows.length+items.length+exact.length;
    const grouped=[];
    for(const [label,entries] of [["Exact matches",exact],["Actions",rows],["Conversations and projects",items]]) {
      if(entries.length)grouped.push(el("h3",label),...entries);
    }
    if(searchFailed){
      const retry=el("button","Project search unavailable · Retry");
      bind(retry,"retry","");
      retry.onclick=()=>refreshProjects().catch(()=>{});
      grouped.push(retry);
    }
    const message=`${count} result${count===1?"":"s"}`;
    if($("switch-count").textContent!==message)$("switch-count").textContent=message;
    $("switch-target").textContent="";
    list.replaceChildren(...(grouped.length?grouped:[el("p","No matching commands, chats or projects.","hint")]));
    if(focus)(grouped.find(row=>row.dataset.key===focus&&!row.disabled)||$("switch-query")).focus();
  }
  $("jump").querySelector("kbd").textContent = /Mac/.test(navigator.platform) ? "⌘ K" : "Ctrl K";
  $("jump").onclick = () => {
    $("switch-query").value = ""; switchResults(); $("switch-dialog").showModal();
    $("switch-results").scrollTop = 0;
  };
  $("switch-query").oninput = switchResults;
  $("switch-dialog").onkeydown = event => {
    if (event.key === "Escape") { event.preventDefault(); $("switch-dialog").close(); return; }
    const rows = [$("switch-query"), ...$("switch-results").querySelectorAll("button:not(:disabled)")];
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
  let planDraft, draftTarget, pending = false;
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
  function monitorDocker(panel, active, report) {
    let stopped = false;
    const update = async () => {
      if (stopped || !active()) return;
      let status;
      try { status = await guideApi("runtime"); }
      catch (error) { status = {message: error.message}; }
      if (stopped || !active()) return;
      const ready = status.status === "ready";
      panel.replaceChildren(el("span", status.message));
      if (status.url) {
        const link = el("a", "Install Docker Desktop ↗");
        link.href = status.url; link.target = "_blank"; link.rel = "noopener noreferrer";
        panel.append(" ", link);
      }
      panel.dataset.ready = String(ready);
      report(ready);
      if (!ready) setTimeout(update, 4000);
    };
    update();
    return () => { stopped = true; };
  }
  function dockerHelp() {
    sheet("docker", "Waiting for Docker");
    modal.oncancel = null;
    const panel = el("p", "Checking Docker…", "runtime-state");
    panel.role = "status";
    const actions = el("div", null, "runtime-actions");
    const close = el("button", "Later"), local = el("button", "Use Local"), retry = el("button", "Retry", "primary");
    retry.disabled = true;
    close.onclick = () => modal.close();
    local.onclick = () => {
      modal.close(); $("options-button").click(); $("execution").value = "local"; $("execution").onchange();
    };
    retry.onclick = () => { modal.close(); $("composer").requestSubmit(); };
    actions.append(close, local, retry);
    modal.append(panel, el("p","Your prompt is saved. Retry when ready, or switch to Local and send again."), actions);
    monitorDocker(panel, () => modal.open && panel.isConnected, ready => {
      retry.disabled = !ready;
      if (ready) $("runtime-heading").textContent = "Docker is ready";
    });
  }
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
    draftTarget = "";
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
    const selected = new Set(q.multiple && old ? old.split(", ") : []);
    const nextTypes = guideButton("Continue", () => save([...selected]), "primary");
    const summary = el("span");
    summary.setAttribute("role", "status");
    function syncChoices() {
      nextTypes.disabled = !selected.size;
      summary.textContent = selected.size ? selected.size + " selected · First: " + [...selected][0] : "Select at least one";
      for (const button of group.children) button.setAttribute("aria-pressed", String(selected.has(button.textContent)));
    }
    if (q.choices.length) {
      guideBody.append(group);
      for (const value of q.choices) {
        const choice = el("button", value, "guide-choice");
        choice.type = "button";
        choice.onclick = () => {
          if (!q.multiple) return guideRun(() => save(value));
          if (selected.has(value)) selected.delete(value);
          else selected.add(value);
          syncChoices();
        };
        choice.setAttribute("aria-label", value);
        choice.setAttribute("aria-pressed", String(old === value));
        choice.onkeydown = event => {
          const delta = {ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1}[event.key];
          if (!delta) return;
          event.preventDefault();
          group.children[(q.choices.indexOf(value) + delta + q.choices.length) % q.choices.length].focus();
        };
        group.append(choice);
        if (value === (q.multiple ? [...selected][0] : old) || (!old && value === q.choices[0])) choice.focus();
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
    if (q.multiple) {
      guideActions.append(summary, nextTypes);
      syncChoices();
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
      const next = guideButton("Continue", () => save(input.value || (q.choices.includes(old) ? old : "")), "primary");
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
    if (d.folder_issue) {
      summary.append(el("p", d.folder_issue, "guide-warning"),
        guideButton("Change folder", () => guideQuestion("folder")));
    }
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
    const revise=async(op,stage,value)=>{
      planDraft=await guideApi("revise",{op,stage,value});
      guideReview();
      const item=Array.from(guideBody.querySelectorAll("[data-stage]")).find(node=>node.dataset.stage===stage);
      if(item)item.open=true;
      (item||guideBody.querySelector(".revision-tools"))?.scrollIntoView({block:"nearest"});
    };
    const tools=el("div",null,"guide-tools revision-tools");
    const width=waves=>Math.max(...waves.map(w=>w.length));
    const changes=Object.entries(d.changes).map(([key,value])=>`${key}: ${value}`);
    guideBody.append(el("p",`Potential parallel tasks: ${width(d.previous_waves)} → ${width(d.waves)}. Builds run in dependency order.`),
      el("p",`Revision ${d.rev} · ${changes.join(", ")||"No milestone changes"}`),tools);
    if(d.excluded.length)guideBody.append(el("p","Excluded with dependents: "+d.excluded.join(", "),"guide-warning"));
    if(!d.session){
      const note=el("input");note.placeholder="Reviewer note";note.setAttribute("aria-label",note.placeholder);
      tools.append(guideButton("Regenerate plan",()=>revise("regenerate")),note,
        guideButton("Save note",()=>revise("note",null,note.value)),
        d.approved?el("strong",`Revision ${d.approved} approved`):guideButton("Approve for export",()=>revise("approve")));
    }
    if(d.approved){
      tools.append(guideButton(`Export approved revision ${d.approved}`,()=>{
        const link=el("a");
        link.download=`plan-${d.digest}.json`;
        link.href=URL.createObjectURL(new Blob([d.export],{type:"application/json"}));
        link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
      }),el("code","SHA-256: "+d.digest));
    }
    for(const note of d.notes||[])guideBody.append(el("p",`Revision ${note.revision} · ${note.text}`));
    const uncovered=d.stages.filter(m=>!m.done?.trim()).flatMap(m=>m.criteria);
    guideBody.append(el("p",uncovered.length?"Missing verification: "+uncovered.join("; "):"All milestones have a verification command."));
    for (const m of d.stages) {
      const detail = el("details", null, "guide-stage");
      detail.dataset.stage=m.id;
      detail.append(el("summary", m.title+(m.locked?" · Locked":"")+(m.optional?" · Optional":"")), el("p", m.task),el("code",m.done||"Missing check"));
      if(!d.session){
        const actions=el("div",null,"guide-tools");
        actions.append(guideButton(m.locked?"Unlock":"Lock approved milestone",()=>revise("lock",m.id)));
        if(!m.locked){
          const criteria=el("textarea");criteria.value=m.criteria.join("\n");criteria.setAttribute("aria-label","Acceptance criteria");
          const follow=el("input");follow.placeholder="Follow-up task";follow.setAttribute("aria-label",follow.placeholder);
          actions.append(guideButton(m.optional?"Make required":"Mark optional",()=>revise("optional",m.id)),criteria,
            guideButton("Save criteria",()=>revise("criteria",m.id,criteria.value)),follow,
            guideButton("Split task",()=>revise("split",m.id,follow.value)));
          if(m!==d.stages.at(-1))actions.append(guideButton("Merge with next",()=>revise("merge",m.id)));
          const deps=el("fieldset");deps.append(el("legend","Run after"));
          for(const other of d.stages.filter(row=>row.id!==m.id)){
            const label=el("label"),box=el("input");box.type="checkbox";box.value=other.id;box.checked=m.after.includes(other.id);
            label.append(box," "+other.id);deps.append(label);
          }
          actions.append(deps,guideButton("Save dependencies",()=>revise("after",m.id,Array.from(deps.querySelectorAll(":checked"),box=>box.value))));
        }
        detail.append(actions);
      }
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
    guideBody.append(el("p", "Builds run on a dedicated branch. New projects get an empty first commit. Cost and duration are unknown. A call in progress may exceed the budget."));
    guideActions.append(guideButton("Save & close", () => wizard.close()), el("span", null, "spacer"));
    if (d.session) guideActions.append(guideButton("Open session", async () => { wizard.close(); await choose(d.session); }));
    if (d.engine.ready && d.can_resume !== false && d.answers.path !== "Explore an idea") {
      const target = el("select");
      target.append(new Option("Docker · project container","docker"),new Option("Local · on this computer","local"));
      target.value = draftTarget || d.execution || d.engine.execution;
      const label = el("label", "Build environment");
      const panel = el("p", "", "runtime-state");
      panel.role = "status";
      const access = el("small");
      label.append(target);
      summary.append(label, panel, access);
      const start = guideButton(d.session ? "Continue build" : "Approve & build", async () => {
        if (!confirm("Allow file edits, " + target.value + " commands and Git commits in " + d.answers.folder + "?\n\n" + access.textContent + "\n" + d.policy)) return;
        planDraft = await guideApi("start", {engine:d.engine, execution:target.value, allow_build:true});
        wizard.close(); await choose(planDraft.session);
      }, "primary");
      guideActions.append(start);
      let stop;
      function showTarget() {
        stop?.();
        const docker = target.value === "docker";
        access.textContent = target.value === d.engine.execution && d.engine.approval === "auto" ?
          "Full access · automatic installs and commands" : "Ask before downloads and guarded commands";
        start.disabled = docker;
        panel.textContent = docker ? "Checking Docker…" : "Tools run directly on this computer.";
        if (docker) stop = monitorDocker(panel, () => wizard.open && panel.isConnected,
          ready => { start.disabled = !ready; });
      }
      target.onchange = () => guideRun(async () => {
        target.disabled = true;
        try {
          if (!d.session) planDraft = await guideApi("execution", {value:target.value});
          draftTarget = target.value;
        } finally {
          target.disabled = false;
          target.value = draftTarget || d.execution || d.engine.execution;
          showTarget();
        }
      });
      showTarget();
    }
  }
  $("add-project").addEventListener("click", () => {
    $("folder-filter").hidePopover();
    if (!wizard.open) wizard.showModal();
    guideRun(guideHome);
  });
  function openPicker(action = "") {
    picker = {action};
    $("new-error").hidden = true;
    $("new-path").value = $("new-session").dataset.workspace || "";
    $("new-dialog").showModal();
  }
  $("welcome-new").onclick = $("new-session").onclick = () => openPicker();
  $("new-form").onsubmit = handle(async event => {
    event.preventDefault();
    const request = picker, dialog = $("new-dialog");
    if (!dialog.open || request.busy) return;
    request.busy = true;
    try {
      const next = await api("/api/workspace", {workspace: $("new-path").value, title: $("new-title").value});
      sessions.unshift(next);
      if (request !== picker || !dialog.open) return;
      await choose(next.id, true);
      if (request !== picker || !dialog.open) return;
      dialog.close();
      if (request.action && sid === next.id) commands().find(([id]) => id === request.action)?.[2]();
    } catch (error) {
      if (request === picker) throw error;
    } finally { request.busy = false; }
  });
  $("options-button").onclick = () => runConfig.current().advanced();
  function readOptions() {
    const effort = options.provider === $("provider").value && options.model === $("model").value ? options.effort : "high";
    const selected = {effort,execution: $("execution").value,provider: $("provider").value, model: $("model").value, approval: $("approval").value, mode: $("mode").value, budget: $("budget").value ? Number($("budget").value) : null, plan: $("plan-file").value.trim(), base_url: $("endpoint").value, skills: Array.from($("skills").querySelectorAll("input:checked")).map(n => n.value)};
    if (selected.mode === "project") {
      selected.learn_from = $("learn-from").value;
      selected.review_rounds = Number($("review-rounds").value);
      selected.visual_review = $("visual-review").checked;
      selected.clear_brief = $("clear-brief").checked;
    }
    return selected;
  }
  $("start-parallel").onclick = async () => {
    const button = $("start-parallel"), status = $("parallel-status");
    if (!sid || button.disabled || !$("options-form").reportValidity()) return;
    button.disabled = true;
    status.textContent = "Preparing worktrees…";
    try {
      const result = await api(route("/parallel"), {
        second:$("parallel-plan").value.trim(),
        options: readOptions()
      });
      location.assign("/?batch=" + encodeURIComponent(result.batch));
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  };
  $("options-form").onsubmit = handle(async event => {
    event.preventDefault();
    const memory = $("project-memory");
    if (!$("memory-label").hidden && memory.value !== memory.defaultValue) {
      const id = memory.dataset.session;
      if (id !== sid) throw new Error("Reopen Run options for this project.");
      const saved = await api(route("/memory"), {previous:memory.defaultValue,text:memory.value});
      if (sid !== id) return;
      state.memory = saved.memory;
      memory.defaultValue = saved.memory;
    }
    options = readOptions();
    saveOptions();
    if (options.provider === "local") setEndpoint(options.base_url);
    toggle(options.provider,true);
    runSummary(); requestId = uid(); await saveDraft(); $("options-dialog").close();
  });
  function syncPrompt() {
    budget.update();
    editor.draw();
    const input = $("prompt");
    $("send").disabled = busy || !input.value.trim();
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 220) + "px";
  }
  $("composer").onsubmit = handle(async event => {
    event.preventDefault(); if (busy || attached || editor.composing()) return;
    if (!sid) return openPicker();
    if (!$("prompt").value.trim()) return;
    if (!options.model || !enabled.current().includes(options.provider)) {
      notice("Choose a model from an enabled provider before sending.");
      $("model-trigger").click();
      return;
    }
    busy = true; $("send").disabled = true;
    try {
      const currentSid = sid, currentRequest = requestId;
      await attachments.validate();
      if(currentSid!==sid||currentRequest!==requestId)return;
      if(!await checkSpend(state,options,()=>api(route("/spend"))))return;
      if(currentSid!==sid||currentRequest!==requestId)return;
      const captions=draft.filter(f=>f.caption).map(f=>`${f.name}: ${f.caption}`);
      const payload = {request_id: requestId, prompt: $("prompt").value+(captions.length?"\n\nImage captions:\n"+captions.join("\n"):""), attachments: draft.map(({name,type,data})=>({name,type,data})), options:{...options,...budget.settings()}};
      livePrompt("Sending…");
      await saveDraft();
      if (currentSid !== sid) return;
      try { await api(route("/messages"), payload); }
      catch (error) {
        if (currentSid === sid && options.execution === "docker" && /Docker/.test(error.message)) {
          dockerHelp(); return;
        }
        throw error;
      }
      if (currentSid !== sid || currentRequest !== requestId) return;
      resetProjectOptions();
      if (currentSid === sid) { $("prompt").value = ""; draft = []; requestId = uid(); drawAttachments(); await saveDraft(); notice(""); await refresh(); }
    } finally { busy = false; syncPrompt(); drawWorker(); }
  });
  $("prompt").oninput = handle(async () => { syncPrompt(); requestId = uid(); await saveDraft(); });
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
    if ((!prefs.enter && !event.metaKey && !event.ctrlKey) || event.key !== "Enter" || editor.composing() || event.isComposing || event.keyCode === 229 ||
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
    runtime = value.runtime || runtime;
    if (!options.execution || savedOptions?.runtimeDefaults?.execution !== runtime.execution ||
        savedOptions?.runtimeDefaults?.approval !== runtime.approval) Object.assign(options, runtime);
    if (value.configuration) {
      const {provider,model} = value.configuration;
      const savedProvider = savedOptions?.provider;
      const available = value.configuration.enabled.includes(savedProvider) ||
        wasEnabled(savedProvider) || ["scripted","local"].includes(savedProvider);
      if (!savedOptions?.model || !available) {
        options.base_url = "";
        options.provider = provider;
        options.model = model;
      }
      configure(value,options);
      runSummary();
    }
    if (!sid && sessions.length && !projectId) sid = sessions[0].id;
    if (!$("prompt").value && !draft.length) await restoreDraft();
    sidebar(); await refresh();
    closedViews.init();
    const turn=params.get("turn");
    if(turn&&params.get("transcript")==="1"&&state?.messages.some(m=>m.id===turn))inspectTranscript(turn);
    if(turn)requestAnimationFrame(()=>{
      const article=document.getElementById("turn-"+turn);
      if(!article)return;
      article.tabIndex=-1;
      article.focus({preventScroll:true});
      article.scrollIntoView({block:"center"});
    });
    const requested = params.get("command");
    if (!logs && requested) {
      const url = new URL(location.href);
      url.searchParams.delete("command");
      history.replaceState(null, "", url);
      if (requested === "notifications") {
        $("jump").click();
        $("switch-query").value = "notifications";
        switchResults();
      } else {
        const entry = commands().find(([id]) => id === requested);
        if (entry) await entry[2]();
      }
    }
  }
  init().catch(() => { offline.publish("Could not connect. Retrying…"); }).then(() => {
    refreshProjects().catch(() => { recent.publish({sessions,projects:[],sid,failed:true,choose:id=>handle(()=>choose(id))()}); })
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
        const list = await api("/api/workspace");
        lastList = Date.now();
        sessions = list.sessions; token = list.token; skills = list.skills; sidebar();
      }
      if (!streamLost && offline.current()) {
        offline.publish(null);
        if (!sid && !watchingId && !projectId && $("run-status").textContent === "Offline") drawWorker();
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
    const preview = state?.messages.at(-1)?.delivery?.preview;
    const watching = ["starting","stopping","reconnecting"].includes(preview?.state) || liveStatus(state?.status) || projectId || projectSnapshot?.status === "running";
    pollTimer = setTimeout(schedule, document.hidden ? 10000 : watching ? 1000 : 3000);
  }
  document.addEventListener("visibilitychange", schedule);
  pollTimer = setTimeout(schedule, 1000);
}
