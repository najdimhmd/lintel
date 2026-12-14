import { ModelPicker } from "./ModelPicker";
import { useState } from "react";
import { panel, offline, runConfig } from "./workspaceState";
import { Activity } from "./Activity";
import { chat, Messages } from "./Conversation";
import { Icon } from "@overbuilt/icons";
import { Button, Dialog } from "@overbuilt/ui";
import { Sidebar } from "./Sidebar";
function Composer() {
  const config = runConfig.useValue();
  const folder = chat.useValue()?.workspace;
  return (
    <div className="compose-stack">
      <form id="composer">
        <div id="attachment-list" aria-label="Attached files" />
        <label className="sr-only" htmlFor="prompt">
          Your message
        </label>
        <textarea
          id="prompt"
          aria-describedby="composer-hint"
          rows={2}
          placeholder="Ask anything, paste an image or attach files…"
        />
        <div className="composer-tools">
          <Button id="attach" aria-label="Attach files" title="Attach files">
            <Icon name="clip" />
          </Button>
          <span className="spacer" />
          <ModelPicker />
          <Button
            id="options-button"
            aria-label="Run options"
            title="Run options"
          >
            <Icon name="sliders" />
          </Button>
          <Button id="stop" hidden>
            Stop
          </Button>
          <Button type="submit" className="primary" id="send" disabled>
            <span id="send-label" className="sr-only">
              Send
            </span>
            <Icon name="up" />
          </Button>
        </div>
        <input
          type="file"
          id="files"
          multiple
          hidden
          accept="image/png,image/jpeg,image/gif,image/webp,.txt,.md,.json,.csv,.log,.py,.js,.ts,.toml,.yaml,.yml"
        />
        <p className="sr-only" id="composer-hint" />
      </form>
      <div className="compose-context">
        <span>
          <Icon name="display" />
          Local
        </span>
        <Button
          id="welcome-new"
          title={
            folder
              ? "Start a conversation in another folder"
              : "Choose a workspace"
          }
        >
          <Icon name="folder" />
          <span>
            {folder?.split("/").filter(Boolean).pop() ||
              folder ||
              "Choose workspace"}
          </span>
        </Button>
        <Button
          id="access-mode"
          title={config.summary}
          onClick={() => document.getElementById("options-button")?.click()}
        >
          <Icon name="shield" />
          {config.access}
        </Button>
      </div>
      {config.details && (
        <div className="compose-details">{config.details}</div>
      )}
    </div>
  );
}
function Workshop({ hidden }: { hidden: boolean }) {
  return (
    <div id="workshop-panel" hidden={hidden}>
      <p id="watching" hidden></p>
      <div className="panel-heading">
        <div>
          <p id="role-label" className="eyebrow" hidden />
          <h2 id="activity-title">Ready when you are</h2>
        </div>
        <span id="run-status">Idle</span>
      </div>
      <div id="progress-strip" hidden>
        <progress
          id="milestone-progress"
          aria-label="Milestones passed"
        ></progress>
        <span id="milestone-count"></span>
      </div>
      <div id="scene" aria-label="Live tool activity">
        <svg
          className="interior"
          viewBox="0 0 600 400"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <defs>
            <linearGradient id="sky" x2="0" y2="1">
              <stop stopColor="var(--sky-top)" />
              <stop offset="1" stopColor="var(--sky-end)" />
            </linearGradient>
            <linearGradient id="wall" x2="0" y2="1">
              <stop stopColor="var(--studio-top)" />
              <stop offset="1" stopColor="var(--studio-base)" />
            </linearGradient>
            <linearGradient id="boards" x2="0" y2="1">
              <stop stopColor="var(--wood-dark)" />
              <stop offset=".32" stopColor="var(--wood)" />
              <stop offset="1" stopColor="var(--wood-dark)" />
            </linearGradient>
            <linearGradient id="pool" x2="0" y2="1">
              <stop stopColor="#ffd592" stopOpacity=".38" />
              <stop offset="1" stopColor="#ffd592" stopOpacity="0" />
            </linearGradient>
            <pattern
              id="bricks"
              width="56"
              height="26"
              patternUnits="userSpaceOnUse"
            >
              <path
                d="M0 0H56M0 13H56M14 0V13M42 13V26"
                fill="none"
                stroke="var(--ink)"
                strokeOpacity=".055"
              />
            </pattern>
            <pattern
              id="glints"
              width="14"
              height="10"
              patternUnits="userSpaceOnUse"
            >
              <path d="M2 2h4v4H2zm7 1h2v3H9z" fill="#ffe5a2" opacity=".65" />
            </pattern>
            <g id="plant">
              <path d="M0 2Q-12-50-37-55Q-37-19 0 2" fill="#47806e" />
              <path d="M0 2Q-22-37 4-72Q23-28 0 2" fill="#7caa7b" />
              <path d="M0 2Q4-40 32-47Q32-13 0 2" fill="#4e917a" />
              <path d="M0 5Q-3-29-32-29Q-27-4 0 5" fill="#96b17b" />
              <path d="M-19 0H19L14 26H-14Z" fill="#bb7453" />
              <rect
                x="-21"
                y="-2"
                width="42"
                height="7"
                rx="2"
                fill="#dd9b6c"
              />
              <path d="M9 5h10l-5 21H6" fill="#8b463e" opacity=".5" />
            </g>
            <g id="lamp">
              <path d="M0 0V22" stroke="#13282c" strokeWidth="3" />
              <path d="M-12 30L-54 121H54L12 30" fill="url(#pool)" />
              <circle cy="29" r="6" fill="#ffe9b1" />
              <path d="M-16 30Q-10 16-5 16H5Q10 16 16 30" fill="#b67844" />
              <rect
                x="-16"
                y="28"
                width="32"
                height="4"
                rx="2"
                fill="#f4cb87"
              />
            </g>
            <g id="view">
              <rect
                x="-45"
                y="0"
                width="90"
                height="88"
                rx="4"
                fill="url(#sky)"
              />
              <path
                className="cloud"
                d="M-38 26q0-6 7-6q6-12 15 0q7-2 8 6z"
                fill="#f5ebd7"
                opacity=".55"
              />
              <path
                d="M-45 50h14V38h10v17h13V28h8v13h10v12h8v-8h13v18h14v25h-90"
                fill="#395064"
                opacity=".7"
              />
              <path
                d="M-45 61h9V48h12v20h7V57h15v9h10V40h13v21h8v-7h16v34h-90"
                fill="#203648"
              />
              <path
                d="M-36 50h12v28h-12zm44-8h13v38H8zm21 15h16v26H29z"
                fill="url(#glints)"
                className="office-lights"
              />
              <path d="M0 0v88M-45 35h90" stroke="#293335" strokeWidth="4" />
              <rect
                x="-45"
                width="90"
                height="88"
                rx="4"
                fill="none"
                stroke="#17262d"
                strokeWidth="6"
              />
              <rect
                x="-51"
                y="87"
                width="102"
                height="6"
                rx="2"
                fill="#936844"
              />
            </g>
            <g id="level">
              <path fill="url(#wall)" d="M0 0h600v146H0z" />
              <path fill="url(#bricks)" d="M0 0h600v146H0z" />
              <path d="M0 128H600V146H0" fill="#152227" opacity=".26" />
              <path d="M0 131H600" stroke="#a17553" strokeWidth="3" />
              <path d="M0 139H600V200H0" fill="url(#boards)" />
              <path
                d="M0 152H600M0 169H600M0 189H600M26 139L-35 194M106 139L66 194M184 139L159 194M260 139L250 194M340 139L350 194M416 139L441 194M494 139L534 194M574 139L635 194"
                fill="none"
                stroke="#231b19"
                opacity=".26"
                strokeWidth="1.4"
              />
              <path d="M0 193H600" stroke="#bb9065" strokeWidth="3" />
              <path d="M0 197H600" stroke="#1a2026" strokeWidth="6" />
              <use href="#lamp" x="29" />
              <use href="#lamp" x="571" />
              <g fill="#1a1717" opacity=".24">
                <ellipse cx="100" cy="149" rx="65" ry="10" />
                <ellipse cx="300" cy="149" rx="65" ry="10" />
                <ellipse cx="500" cy="149" rx="65" ry="10" />
              </g>
            </g>
          </defs>
          <use href="#level" />
          <use href="#level" y="200" />
          <use href="#view" x="200" y="21" />
          <circle cx="222" cy="39" r="9" fill="#fff0bf" />
          <use href="#view" transform="translate(400 21) scale(-1 1)" />
          <use href="#plant" transform="translate(579 125) scale(.58)" />
          <use href="#plant" transform="translate(21 123) scale(.7)" />
          <use href="#plant" transform="translate(198 318) scale(.96)" />
          <use href="#plant" transform="translate(573 329) scale(.5)" />
          <use href="#lamp" x="200" y="200" />
          <use href="#lamp" x="400" y="200" />
          <g transform="translate(367 257)">
            <rect width="66" height="50" rx="3" fill="#18292b" />
            <rect x="3" y="3" width="60" height="44" rx="2" fill="#b9936f" />
            <g fill="#e5ddc6">
              <rect
                x="7"
                y="7"
                width="24"
                height="32"
                transform="rotate(-5 17 15)"
              />
              <rect
                x="38"
                y="8"
                width="19"
                height="16"
                transform="rotate(8 48 19)"
              />
            </g>
            <path
              stroke="#529487"
              strokeWidth="2"
              fill="none"
              d="M13 34V20l7 3 7-8M40 13l11 2m-11 2 7 1"
            />
            <circle cx="17" cy="9" r="2" fill="#c57457" />
            <circle cx="48" cy="10" r="2" fill="#c57457" />
            <rect x="40" y="28" width="13" height="13" fill="#f0c66b" />
          </g>
          <g transform="translate(14 296)" fill="#ac7b54">
            <rect width="34" height="25" rx="2" />
            <rect x="3" y="27" width="36" height="23" rx="2" />
            <path d="M4 5H29M8 33H35" stroke="#63452e" strokeWidth="3" />
            <path d="M14 0h8v11h-8zm2 27h9v12h-9z" fill="#e2b18d" />
          </g>
        </svg>
        <button className="station" data-place="board">
          <span className="station-art">▤</span>
          <strong>Plan</strong>
          <small>Next steps</small>
        </button>
        <button className="station" data-place="shelf">
          <span className="station-art">▥</span>
          <strong>Files</strong>
          <small>Read & explore</small>
        </button>
        <button className="station" data-place="desk">
          <span className="station-art">⌨</span>
          <strong>Build</strong>
          <small>Write & edit</small>
        </button>
        <button className="station" data-place="terminal">
          <span className="station-art">›_</span>
          <strong>Terminal</strong>
          <small>Run commands</small>
        </button>
        <button className="station" data-place="bench">
          <span className="station-art">✓</span>
          <strong>Tests</strong>
          <small>Check the work</small>
        </button>
        <button className="station" data-place="window">
          <span className="station-art">◎</span>
          <strong>Web</strong>
          <small>Look things up</small>
        </button>
        <div id="worker" aria-hidden="true"></div>
      </div>
      <div className="activity-caption">
        <div>
          <strong id="activity-label">Workshop idle</strong>
          <span id="activity-detail">Tool activity will appear here.</span>
        </div>
        <span id="parallel"></span>
      </div>
      <div id="recent-tools" hidden>
        <span>Recent</span>
        <div id="tool-trail"></div>
      </div>
      <a id="project-link" hidden target="_blank" rel="noopener">
        Open milestone workshop ↗
      </a>
      <div className="panel-heading activity-heading">
        <h3 id="feed-title">Activity</h3>
        <button id="follow" aria-pressed="true">
          Following live
        </button>
      </div>
      <div id="activity" aria-label="Recent recorded events">
        <Activity />
      </div>
    </div>
  );
}
function Preview({ hidden }: { hidden: boolean }) {
  return (
    <div id="preview-panel" hidden={hidden}>
      <div className="panel-heading">
        <h2>Live preview</h2>
        <span id="preview-status">No address selected</span>
      </div>
      <form id="preview-form">
        <label htmlFor="preview-url">Your app’s local address</label>
        <div className="url-row">
          <input
            id="preview-url"
            placeholder="http://localhost:3000"
            type="url"
            required
          />
          <button className="primary">Open</button>
        </div>
      </form>
      <div className="preview-tools">
        <button id="preview-desktop" aria-pressed="true">
          Desktop
        </button>
        <button id="preview-mobile" aria-pressed="false">
          Mobile
        </button>
        <button id="preview-refresh">Reload</button>
        <button id="preview-copy">Copy URL</button>
        <a id="preview-external" target="_blank" rel="noopener">
          Open tab ↗
        </a>
      </div>
      <p className="hint">
        Use the address your dev server reports. The embedded app uses its own
        live reload; opening it does not mean tests passed.
      </p>
      <div id="preview-frame-wrap">
        <iframe
          id="preview-frame"
          title="Local application preview"
          sandbox="allow-scripts allow-forms allow-same-origin allow-popups"
          referrerPolicy="no-referrer"
        ></iframe>
      </div>
      <p className="hint">If the app prevents embedding, use Open tab.</p>
    </div>
  );
}
function Logs() {
  return (
    <section id="logs-panel" hidden>
      <div className="panel-heading">
        <h2>Recorded events</h2>
        <a id="back-workspace" href="/workspace">
          Back to workspace
        </a>
      </div>
      <p id="log-empty" className="hint" hidden></p>
      <div className="log-tools">
        <label>
          Run <select id="log-run"></select>
        </label>
        <label>
          Filter <input id="log-filter" placeholder="Tool, error, command…" />
        </label>
        <button id="log-copy">Copy visible</button>
        <a id="log-download" hidden>
          Download complete events
        </a>
      </div>
      <p className="hint" id="log-scope">
        Events are keyed by recorded identity. Repeated tool calls remain
        separate.
      </p>
      <div id="full-log">
        <Activity logs />
      </div>
      <button id="more-logs" hidden>
        Show more
      </button>
      <details id="console-panel">
        <summary>Process console</summary>
        <pre id="console"></pre>
      </details>
    </section>
  );
}
function RunOptions() {
  return (
    <Dialog id="options-dialog" aria-labelledby="options-title">
      <form id="options-form">
        <header>
          <h2 id="options-title">Run options</h2>
          <p className="hint" id="mode-detail"></p>
        </header>
        <div className="option-body">
          <div className="option-grid">
            <label>
              Mode
              <select id="mode">
                <option value="task">Task</option>
                <option value="project">Project plan</option>
              </select>
            </label>
            <label id="plan-label">
              Plan file
              <input id="plan-file" placeholder="plans/next.toml" required />
            </label>
          </div>
          <fieldset id="project-controls" hidden>
            <legend>Review for the next message</legend>
            <div className="option-grid">
              <label>
                Reuse checks from
                <select id="learn-from">
                  <option value="">Current project only</option>
                </select>
              </label>
              <label>
                Review limit per milestone
                <input
                  id="review-rounds"
                  type="number"
                  min="1"
                  step="1"
                  defaultValue="2"
                  required
                />
              </label>
            </div>
            <p className="hint">
              Only general checks from resolved findings carry over. Code, text
              and images stay separate.
            </p>
            <label className="choice">
              <input type="checkbox" id="visual-review" />
              <span>
                Require visual review
                <small>
                  Send 1–4 screenshots from the plan’s preview command to the
                  reviewer.
                </small>
              </span>
            </label>
            <label className="choice">
              <input type="checkbox" id="clear-brief" />
              <span>
                Replace the saved brief and images
                <small>
                  By default, text accumulates up to 24,000 characters. New
                  images replace earlier ones.
                </small>
              </span>
            </label>
          </fieldset>
          <div className="option-grid">
            <label>
              Provider
              <select id="provider">
                <option value="claude-code">Claude subscription</option>
                <option value="anthropic">Anthropic API</option>
                <option value="openai">OpenAI API</option>
                <option value="openrouter">OpenRouter</option>
                <option value="local">Local endpoint</option>
                <option value="scripted">Offline smoke test</option>
              </select>
            </label>
            <label>
              Model
              <input id="model" required />
            </label>
            <label>
              Budget per run (USD equivalent)
              <input
                id="budget"
                type="number"
                min="0.01"
                step="0.01"
                placeholder="No monetary cap"
              />
            </label>
            <label>
              Tool approval
              <select id="approval">
                <option value="deny">Deny actions that need approval</option>
                <option value="auto">
                  Automatically approve guarded actions
                </option>
              </select>
            </label>
          </div>
          <label id="endpoint-label">
            Local model endpoint
            <input id="endpoint" placeholder="http://localhost:11434/v1" />
          </label>
          <details id="guidance">
            <summary>
              Optional guidance <span id="skill-count"></span>
            </summary>
            <div id="skills"></div>
          </details>
          <p className="hint">
            Subscription costs are API estimates. A request already in progress
            can exceed your budget.
          </p>
        </div>
        <div className="dialog-actions">
          <button type="button" data-close="">
            Cancel
          </button>
          <button className="primary">Save options</button>
        </div>
      </form>
    </Dialog>
  );
}
function Planner() {
  return (
    <Dialog id="project-guide" aria-labelledby="guide-title">
      <div id="guide-scroll">
        <div className="guide-top">
          <strong id="guide-step">Project planner</strong>
          <button data-close="" aria-label="Close planner">
            ×
          </button>
        </div>
        <progress id="guide-progress" hidden></progress>
        <h2 id="guide-title" tabIndex={-1}>
          Your projects
        </h2>
        <p id="guide-caption"></p>
        <div id="guide-body"></div>
      </div>
      <p id="guide-error" role="alert"></p>
      <div id="guide-actions"></div>
    </Dialog>
  );
}

function WorkspaceHeader() {
  const error = offline.useValue();
  return (
    <>
      <header className="topbar">
        <div className="session-title">
          <h1 id="title">New conversation</h1>
          <p id="workspace-path"></p>
        </div>
        <span id="spend" />
        <a id="logs-link" href="/logs" aria-label="Run logs" title="Run logs">
          <Icon name="pulse" />
          Logs
        </a>
        <PanelToggle />
      </header>
      {error && (
        <div className="offline-warning" role="status">
          {error}
        </div>
      )}
      <div id="notice" role="status" hidden />
    </>
  );
}

function PanelToggle() {
  const [collapsed, setCollapsed] = useState(false);
  const label = collapsed ? "Show activity panel" : "Hide activity panel";
  return (
    <Button
      id="toggle-panel"
      title={label}
      aria-label={label}
      aria-controls="inspector"
      aria-expanded={!collapsed}
      onClick={() => {
        setCollapsed(!collapsed);
      }}
    >
      <Icon name="panels" />
    </Button>
  );
}

function Inspector() {
  const view = panel.useValue();
  const views = [
    ["workspace", "Workshop", "layers"],
    ["preview", "Preview", "display"],
    ["changes", "Changes", "changes"],
  ] as const;
  return (
    <section
      id="inspector"
      className="right-pane"
      aria-label="Project activity"
    >
      <nav className="tabs" aria-label="Project views">
        {views.map(([id, name, icon]) => (
          <Button
            key={id}
            data-view={id}
            aria-pressed={view === id}
            aria-controls={
              id === "workspace" ? "workshop-panel" : id + "-panel"
            }
          >
            <Icon name={icon} />
            {name}
          </Button>
        ))}
      </nav>
      <Workshop hidden={view !== "workspace"} />
      <Preview hidden={view !== "preview"} />
      <div id="changes-panel" hidden={view !== "changes"}>
        <div className="panel-heading">
          <h2>Working tree changes</h2>
          <button id="changes-refresh">Refresh</button>
        </div>
        <p className="hint">
          Current uncommitted changes in this conversation’s workspace.
        </p>
        <pre id="changes-output">Choose a conversation first.</pre>
      </div>
    </section>
  );
}

function Conversation() {
  return (
    <section className="conversation" aria-label="Conversation">
      <div id="messages">
        <Messages>
          <div className="welcome">
            <h2>What should we build?</h2>
            <Button
              id="welcome-plan"
              onClick={() => document.getElementById("add-project")?.click()}
            >
              or start with a project plan
            </Button>
          </div>
        </Messages>
      </div>
      <Composer />
    </section>
  );
}
export function Workspace() {
  return (
    <>
      <div className="shell">
        <Sidebar />
        <main className="main">
          <WorkspaceHeader />
          <div className="working-area">
            <Conversation />
            <Inspector />
          </div>
          <Logs />
        </main>
      </div>
      <Dialog id="switch-dialog" aria-label="Quick switch">
        <div className="switch-head">
          <input
            type="search"
            id="switch-query"
            autoFocus
            aria-label="Find a conversation or project"
            placeholder="Search conversations and projects"
          />
          <button data-close="" aria-label="Close quick switch">
            Esc
          </button>
        </div>
        <div id="switch-results"></div>
      </Dialog>
      <Dialog id="station-dialog" aria-labelledby="station-name">
        <p className="eyebrow">RECENT ACTIVITY</p>
        <h2 id="station-name"></h2>
        <ul id="station-list"></ul>
        <div className="dialog-actions">
          <button data-close="">Close</button>
        </div>
      </Dialog>
      <Dialog id="new-dialog">
        <form id="new-form">
          <p className="eyebrow">NEW CONVERSATION</p>
          <h2>Choose your workspace</h2>
          <label>
            Project folder
            <input
              id="new-path"
              required
              placeholder="/path/to/your/project"
              autoComplete="off"
            />
          </label>
          <label>
            Name
            <input
              id="new-title"
              placeholder="A useful name for this conversation"
            />
          </label>
          <p className="hint">
            The agent works in this folder. Keep one active conversation per
            workspace.
          </p>
          <div className="dialog-actions">
            <button type="button" data-close="">
              Cancel
            </button>
            <button className="primary">Create conversation</button>
          </div>
        </form>
      </Dialog>
      <RunOptions />

      <Planner />
    </>
  );
}
