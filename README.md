# Lintel

A coding-agent harness that builds a project milestone by milestone, has every milestone checked
and reviewed, and lets you watch it work.

- **Run an agent on a task** with planning on or off, the full tool set or bash only, and five
  tiers of context management, on Claude (subscription or API key), OpenRouter or any
  OpenAI-compatible server.
- **Compare settings** on built-in tasks, SWE-Bench Verified or Terminal-Bench, the way *An
  Empirical Study of Harness Design for Coding Agents* (arXiv 2609.20804) does. The agent loop
  follows that paper's design; every prompt is this project's own wording.
- **Build a project from a plan**: each milestone has a done-check that must pass, an independent
  reviewer, paths the builder may not touch, and a final gate over the whole. Runs are resumable
  and wait out usage limits.
- **Watch a build** in the browser, live or replayed from its logs: a workshop where the builder
  and the reviewer walk to what they are doing, a store room of every build so far, and the
  whole road when a series of plans builds one large piece of software.

![A build's page: the workshop](https://raw.githubusercontent.com/najdimhmd/lintel/main/docs/img/workshop.png)

![The first page: the store room](https://raw.githubusercontent.com/najdimhmd/lintel/main/docs/img/store-room.png)

To see the pages with a made-up build, with no model and no key:

```bash
pip install lintel-harness
lintel watch --demo --open
```

## The agent loop

The ReAct loop is fixed; the three components the paper studies are swappable:

| Component | Options | Code |
|---|---|---|
| Planning | on / off (`update_plan` and its reminders) | `planning.py`, `tools/auxiliary.py` |
| Action space | full tool set / bash-only (a base prompt and tool rules for each) | `tools/`, `prompts.py` |
| Context management | T0–T4 over elision (M1), recall (M2), summarization (M3) | `context/` |

Fixed substrate (same in every setting): workspace guard incl. symlinks, read-before-write with
content hashes, allow/ask/deny permissions, post-edit ruff → pyflakes → syntax diagnostics, stuck
detection (remind at 5 identical / 5 identical-failing calls, stop at 8 identical failures),
300 steps, 16,384 output tokens per turn, 24k-char tool results, up to 8 parallel read-only calls.

## Install

```bash
pip install lintel-harness                               # or: uv tool install lintel-harness
lintel setup                                             # a short welcome
```

The command is `lintel`. `lintel-harness` is the same command under a second name, for a machine
where another tool already owns `lintel`. To work on the code, from a clone:

```bash
uv venv --python 3.12 && uv pip install -e '.[dev]'      # add ,harbor for the Harbor adapter
source .venv/bin/activate                                # puts the command on your PATH
```

`lintel setup` asks what does the thinking (your Claude subscription, an Anthropic, OpenRouter or
OpenAI key, or a server of your own), which model, the key when one is needed and is not set yet,
and an optional file of house rules for every build. It saves the answers to
`~/.config/lintel/env`, readable by your account alone, and shows how to open the watch page. Run
it again to change anything. The command with nothing after it does the same the first time.

The default provider, `claude-code`, uses your Claude subscription through the logged-in
`claude` CLI (`claude -p` headless): no API key needed. API-key providers read keys from the
environment or `~/.config/lintel/env` (`KEY=value` lines, never overriding variables already
set). A key goes only to the service it belongs to: an endpoint of your own (`--base-url`) gets a
key only when `--api-key-env` names one (or `LINTEL_API_KEY_ENV`, for the `LINTEL_BASE_URL` it
was saved with), and commands the agent runs do not inherit any of them.

## Run one task

```bash
lintel run -w path/to/repo -t "Fix the failing date parser" \
  --provider anthropic --model claude-sonnet-5-5 --tier T4 --context-window 128k
lintel run -w repo --task-file issue.md --provider openrouter \
  --model nvidia/nemotron-3-super-120b-a12b --no-planning --action-space bash
lintel run -w repo -t "..." --provider local --base-url http://localhost:30000/v1 --model my-model
```

Providers: `claude-code` (default; Claude subscription via `claude -p`, `--model haiku|sonnet|opus`
or a full model ID), `anthropic` (Messages API with an API key: streaming, adaptive thinking,
prompt caching),
`openai` (api.openai.com), `openrouter`, `local` (any OpenAI-compatible server: SGLang, vLLM,
Ollama), `scripted` (offline no-op for smoke tests). Each run writes `runs/<stamp>-<slug>/`:
`events.jsonl` (timeline), `turns.jsonl` (verbatim turns before compaction), `result.json`,
`system_prompt.json`, and `events/` (the recall store, T2/T4). `--env docker --docker-image IMG`
runs every tool inside a container instead of on the host.

Approval: `--approval auto` (the default) approves "ask" actions; the deny-list still refuses
the commands it recognises (`rm -rf`, `sudo`, `git push` and the like). It is a guard rail, not a
sandbox: a program the agent runs can still do what the list names (see "Where the paper is
silent"). `interactive` asks you first, `deny` refuses them. A build (`lintel project`) asks in
its terminal and on the watch page at once.

## Evaluate settings (the paper's protocol)

```bash
lintel tasks                                    # 6 SWE-style + 6 terminal tasks, hidden tests
lintel eval --settings T4/128k T0/32k T4/32k T4/128k/-plan T4/128k/bash \
  --provider anthropic --model claude-haiku-5-5 --out evals/haiku
lintel eval --matrix paper ...                  # all 22 settings: T0–T4 × 32/64/96/128k + 2 ablations
lintel report evals/haiku                       # SR, cost, overflow, peak context, M1/M2/M3 use,
                                                 # exact McNemar + Benjamini–Hochberg per family
lintel judge evals/haiku --provider anthropic --model claude-sonnet-5-5
                                                 # the trajectory judges: phase labels, failure
                                                 # stages, profiles, termination stats
lintel agreement human_labels.json              # judge vs human: raw agreement, Cohen's kappa
```

Reports are split per model and per benchmark kind (SWE vs terminal), and the McNemar/BH
families are formed within each split, as in the paper.

Setting strings: `T<0-4>/<window>[/-plan][/bash]`. Eval runs resume by experiment identity, and
error rows are retried. Any directory of tasks with `task.json` + `repo/` + `hidden/` works as
`--suite`. Add `"check": {"unittest": "tests_hidden", "tests": N}` or
`"check": {"script": "tests_hidden/check.py"}` to get the trusted verifier. Without one, the
`verify` shell command is used, and only its exit code counts.

## Build a project milestone by milestone

How to lead such a build (the contract, tests that judge, the outside review, what to do after a run)
is in [docs/leading-a-build.md](docs/leading-a-build.md).

`lintel project plan.toml -w REPO` runs the agent through a TOML plan, one milestone at a time,
in one git repository. Each milestone has a task and a `done` command; when the command exits 0,
the milestone is committed with the repository's own git identity. A failing check is retried
with its output. State lives outside the repo (`--out`, default
`~/.local/state/lintel/projects/NAME-HASH`; an `--out` inside the repository is refused), so
re-running the command resumes.

```toml
name = "habit-app"
goal = "A habit tracker: Expo app in app/, FastAPI backend in backend/."
kind = "app"                                  # what it builds: its rules and checks follow
design = "Calm and warm: paper tones, one green accent, big friendly type"
specs = ["specs/product.md"]                 # the agent is told to read these first
protect = ["specs/**", "tests/acceptance/**"] # changes here are reverted

[[milestone]]
id = "auth"
title = "Sign-up and login API"
task_file = "tasks/02-auth.md"                # or task = """..."""
done = "cd backend && pytest -q"
checkpoint = true                             # pause for review before the next milestone
criteria = [                                  # what must be true, each proven by a test
  "a second sign-up with the same email is refused with 409",
  "a wrong password and an unknown email give the same answer",
]
```

**What it builds.** `kind` says what the project is and brings the rule packs that fit it:

| `kind` | for | packs | screens |
|---|---|---|---|
| `site` | pages to read: a company, a person, an event | `screens`, `site` | own look, layout check |
| `store` | a shop people buy from | `screens`, `store`, `going-live` | own look, layout check |
| `portfolio` | work shown to be hired | `screens`, `portfolio` | own look, layout check |
| `app` | a web app people sign in to | `screens`, `app`, `going-live` | own look, layout check |
| `game` | a game in the browser | `screens`, `game` | own look, layout check |
| `dashboard` | a business tool: tables, forms, figures | `ui` | the shipped UI kit |
| `books` | an app that keeps the books | `ui`, `system-of-record`, `going-live` | the shipped UI kit |
| `api` | a service other programs call | `api`, `going-live` | none |
| `cli` | a command-line tool | `cli` | none |

`design` says in words how the screens should look (a mood, a brand, a site to take after), and
every builder and reviewer is given it. With none, the first milestone that draws a screen chooses
one direction that fits the subject and the people it is for, keeps its colours, type and spacing
in one place, and writes the choice in the notes; later screens keep to it. A plan without `kind`
gets the core rules only.

**Acceptance criteria.** A milestone's `criteria` are given to its builder as a numbered list:
each must be true at the end, each needs a test that fails when it stops being true, and the
builder names that test in its summary. The reviewer is given the same list, finds and runs the
test for each one, and reports a criterion that is not met, or that no test would catch, as
blocking. The `done` command stays the judge the harness itself runs; criteria say in words what
it and the tests must cover.

**The final gate.** A milestone is committed when its own check passes, so a later milestone can
break an earlier one unseen. When the last milestone has passed (and before its checkpoint asks
anyone to approve), the harness checks the finished work as a whole, on the commit it ends on:

```toml
final = ["cd backend && pytest -q", "python tools/replay.py --held-out"]  # run at the end only
final_timeout = 1800                          # seconds for each of them (the default)
recheck = true                                # every milestone's done-check again (the default)
```

- every milestone's `done` command is run again, then each `final` command. One that fails or
  runs out of time fails the project with exit status 1, though every milestone passed;
- the builders are told that there is a gate and never what `final` runs, so `final` is the place
  for golden tests and held-out data: answers known in advance that no builder was shown. Keep
  what they read outside the repository or under `protect`;
- the result is kept in the state (`final`), its output in `final/check.txt`, and
  `lintel watch` shows it. A pass is remembered for the commit and the commands it was given;
  a new commit or a changed plan runs it again, and a plan with no gate left forgets the result;
- the gate judges a commit, so it runs, and a remembered pass counts, only on a clean tree. A
  finished project with uncommitted changes is refused with exit status 4 before anything is
  run: commit or discard them and run the same command again;
- after each command the tree is put back as the commit left it, and the branch, `HEAD` and git
  config are compared as they are after a done-check. A command that commits has its commits
  taken back and fails the gate; one that switches branch, rewrites history or edits git config
  fails it too, and nothing more is run on a repository that is no longer where it was;
- Ctrl-C during a gate command (or a done-check) kills that command and everything it started,
  puts the tree back, and stops with exit status 4; the gate has then neither passed nor failed
  and runs again next time;
- a limit: files git ignores that were there before a check are left as the check leaves them
  (only ignored files a check creates are removed). A check that needs a clean scratch file
  makes its own;
- a check that fails because the disk filled up judged nothing. When its output carries the
  system's own message (`No space left on device` and the like) and free space on the workspace's
  or the temp folder's disk was seen under 1 GB while it ran, the run stops with exit status 4,
  says so with the space free now, and the failure is not counted. The same holds for a milestone's done-check, whose builder is not sent to fix it.
  Free some space and run the same command again;
- to fix a failure, `--redo MILESTONE` (which also forgets the gate's result) or fix it by hand,
  commit, and run the same command again. `--prove-red` checks that every `final` command fails
  before any work, and `--dry-run` lists the gate. `recheck = false` is for plans whose checks
  are meant to stop passing later.

Guards:

- it refuses `main`/`master` (unless `--allow-main`) and a dirty tree;
- it stops without committing if the agent or the done-check edits git config (`config`,
  `config.worktree`, `info/`, `hooks/`, found through `git rev-parse`, so linked worktrees count;
  a step that installs hooks, such as `pre-commit install`, stops the run the same way),
  rewrites history, or switches branches. After such a stop no git command touches the working
  tree, and the next run refuses to start until the config is put back or you pass
  `--trust-git-config`;
- it never runs git inside a repository nested in the workspace: an attempt that makes one
  (`git init` in a subfolder, as some scaffolders do) fails with a note to remove its `.git`, and
  changes inside a submodule of yours are not staged;
- it clears `assume-unchanged` and `skip-worktree` marks before judging, so no changed file hides
  behind one (a sparse checkout's own absent files stay as they are);
- done-checks, the final gate and previews run without the provider keys in their environment;
- it reverts protected paths changed by the agent or by the done-check, and re-checks everything
  right before committing;
- it folds the agent's own commits into the milestone commit;
- it warns when a done-check already passes before any work;
- it allows one run per repository at a time (a lock in the git dir), and journals each attempt,
  so a crash leaves a state that resume recognises, cost included;
- on resume it refuses a different branch, a detached HEAD, or history that no longer contains a
  finished milestone's commit;
- an interrupted agent stops the project instead of being checked and committed, and so does
  an interrupt during a done-check, whose command is killed first.

After a milestone's check passes, a second agent with a fresh context reviews the work against
the task (`--no-review` to skip, `--review-model` to use another model, `review = false` in the
plan or on a milestone). Findings it marks blocking go back to the builder for one more pass
before the commit; the rest are kept for a person and printed at checkpoints and by `--notes`.
Whatever the reviewer changes in the tree is thrown away. Nothing is committed without a finished
review: one that cannot be read is run once more, and a second failure, a backend error or a
spent budget stops the run with the work kept. A fixing pass that ends early leaves its findings
open. The builder is shown the reviewer's general checks in the same words, and is told its work
waits for a review only when it does. Every builder prompt carries a short
list of working rules, to which a plan can add its own with `rules = [...]`, and each earlier
milestone's closing summary.

The owner's rules are given to every builder and reviewer: `--rules FILE[#HEADING]` (one
markdown section of a file), `LINTEL_RULES` (`;`-separated, usually set in
`~/.config/lintel/env`), the plan's `rules_files`, and the repository's own `CLAUDE.md`,
`.claude/CLAUDE.md`, `AGENTS.md`, `.cursor/rules/*.mdc`, `.kiro/steering/*.md` and
`.github/copilot-instructions.md`. Rule packs ship with the harness in `rules/` and are named as
`pack:NAME` wherever a rules file is: one per `kind` (`screens`, `site`, `store`, `portfolio`,
`app`, `game`, `api`, `cli`), `going-live` (anything that runs on a server), `system-of-record`
(the app keeps the books), `replacing-a-system` (another system's data is the judge),
`erp-reader`, `outside-data` and `ui` (a business tool's screens: the kit, tables, forms, money,
right-to-left, phone first). The reviewer reports a breach as blocking. `--no-rules` leaves them
all out. A prompt carries 80,000 characters of rules (`LINTEL_RULES_LIMIT` changes that), the
UI-kit rule first; a run whose rules are longer starts with a warning naming what is cut or left out. `LINTEL_PROTECT` (`;`-separated globs) adds protected paths to every plan, and
`LINTEL_COMMIT_TEMPLATE`, a plan's `commit` or a milestone's `commit` set the commit subject
(default `{id}: {title}`).

A UI kit keeps a build on one design system. The one in `kit/` ships with the harness:
`kit.html` (every component, rendered, with the markup to copy), `kit.css`, `kit.js`,
`assistant.js` (an AI chat page), and a layout audit, `audit.html` with its runner `audit.py`,
which frames each page at phone widths in headless Chrome and fails on sideways scroll, clipped
text, things off screen or cut off by a box that hides them, small tap targets or a web font that
did not load. It is a look for business tools, so it is used only when asked for: `kind =
"dashboard"` or `"books"`, `kit = true`, `kit = "DIR"` (relative to the plan) or `--kit DIR`.
`LINTEL_KIT` names the kit to use when a plan asks for one without naming it; it does not bring
one to a plan that did not ask. Then on the first run the kit is copied into the workspace as `ui-kit/`, where the
first milestone's commit picks it up, and every builder and reviewer is told to build screens from
it, rebrand it from the client's own logo, and get the audit to exit 0. A workspace that already
has `ui-kit/` keeps its own copy. Any other project with screens gets its own look and the layout
audit alone, copied into `ui-audit/`, which every screen must pass. `--no-kit` or `kit = false`
leaves the kit out; a `dashboard` or `books` plan without it gets the `screens` pack in place of
`ui`, which builds from the kit.

A milestone can set `preview = "command"`. It runs after the check passes with
`LINTEL_PREVIEW_DIR` pointing at a folder for screenshots, always stops at a checkpoint, and the
checkpoint lists what it wrote. Whatever the command changes in the repository is discarded, and
its failure does not fail the milestone.

`project` defaults to a 200k context window. With the `claude-code` provider, one prompt-cached
Claude Code session is kept per agent run (`--no-sessions` for stateless calls), a step the
safety filter flags is retried and then handed to a fallback model, and an attempt cut short by
the backend is not counted as one of the milestone's retries. A usage limit stops the run so
the same command can resume it later.

`--max-cost` caps the whole plan; each attempt gets the remainder as its own limit. `--dry-run`
prints the plan and the next prompt. `--yes` approves checkpoints, and `--redo ID` forgets a
milestone and everything after it. Exit codes: 0 done, 1 failed, 2 awaiting review, 3 over
budget, 4 stopped.

For a long build left on its own:

- `--prove-red` runs every unfinished milestone's done-check on the tree as it is and exits 1 if
  any already passes. Nothing is built, the tree must be clean, and what a check leaves behind is
  removed before the next one. Run it before the first real run.
- `--yes --approval auto --wait-on-limit 30` approves checkpoints and tool calls, and after a stop
  at the model's usage limit, or when the model backend cannot be reached, waits 30 minutes and
  runs again, up to `--max-waits` times (48).
- `--review-rounds 2` has the fix made after a review reviewed as well. A fix made after the last
  allowed review is checked by the done-check only; the log and `--notes` say so, so look at it yourself.
- A milestone that fails every attempt ends with the builder's last words in the log, and `--notes`
  keeps them, with anything shaped like a credential masked: a builder that says a protected test cannot be passed is often right.
- When a milestone stops and you commit on the branch before running again (a corrected test, say),
  run again with `--keep-commits`: the milestone continues from your commit, so a protected file you
  fixed is kept. Without the flag the run refuses and lists the new commits, since a process the
  agent left behind could have made them; `--redo` refuses the same way. A stop folds the agent's
  own commits back into the tree. After a crash nothing on top is kept.
- When a crash or a restart cuts a review off, the reviewer's edits may still be in the tree
  (reviewers change code to see whether the tests notice). The next run asks you to switch back if
  the branch changed and to say whether commits made since are yours (`--keep-commits`). It then
  compares the tree, new files included, with the builder's work as the review was given it plus
  those commits. The same: it goes on. Not the same: it stops, names the files and gives the commands
  that put the builder's work back; `--keep-tree` says the changes are yours.
- With a `notes_file`, the reviewer is told the file is meant to change, so a rule against committing
  documents is not reported against it at every milestone.
- `notes_file = "docs/NOTES.md"` in the plan names a file the builders keep for each other. It is
  exempt from by-type patterns such as `**/*.md`; it must be a `.md` or `.txt` file outside every
  folder the plan protects.
- Earlier milestones' closing summaries are carried in full for the newest six; older ones are cut
  to their first line, so a long plan's prompts stay bounded.

## Watch a build

```
lintel watch            # http://127.0.0.1:8787/
lintel watch --demo     # a made-up build that plays forever, to see the page without running one
```

A local page over the folders `lintel project` writes, drawn from what the harness itself
recorded. It only reads, except to pass on your answer to a question a build asks.

**When a build asks.** A checkpoint, or a tool call under `--approval interactive`, asks in the
build's terminal and on this page at once, and the first answer counts; when both come at the
same moment and differ, the answer is no. The page opens the
question in a dialog with its answer buttons, starts the tab's title with "● Waiting for you",
lists every build that waits at the top of the first page, and can tell you with a browser
notification (the dialog offers to turn it on). A build with no terminal, started in the
background, waits for the page. A request too long to show whole (over 16,000 bytes as stored) is
shown by both ends with what is left out marked; a request to run a command with parts hidden
because they look like secrets is shown masked. For either, the page takes only a no. The page takes answers only while it listens on this computer
(the default): an answer must come from the page itself, carry a token the server gave it, and
name the question the build is asking now; the build reads it from its own folder.

**Every build.** The first page has one store room per repository. Each build is a bay of
shelves, each milestone a tower of crates, and each crate one run: its band says how the run
ended (a builder pass that passed, one that failed its check, one cut short, a review, a review
that sent work back) and its height what it took. A switch changes the height between cost,
agent time and the number of runs. The repository's figures hang on the wall as plaques, and a
character keeps the room: asleep when nothing is building, at work when something is, and it
says which. Pointing at a tower says what that milestone took; clicking it opens its story with
links to open or replay it. When each run happened is folded under the room. The run still
going is a glowing crate that grows with what it has cost so far, in a lit bay, and every figure
on the page counts it. A build that is running now also sits on top of the page with the agent,
what it is doing, and the five steps as a small belt with the milestone's parcel at the step it
is on. While the harness runs a milestone's done-check the builder is shown waiting at the
check, not as a failed pass.
Builds kept in a temporary folder are folded away.

**The whole road.** A large piece of software is built as a series of plans, one after another.
A `roadmap.toml` beside the plan files lays them out from start to finish, and the first page
then shows the series as one road: which phase it is in out of how many, milestones done out of
the total (with the plans not written yet counted at a guessed size), plans built, and days to
the end date. Below those figures the road is drawn through a small land, from a house at the
start to a finish gate at the end date. Each milestone is a stone on the road (paved once built,
dotted while its plan is not written), each step done by hand a diamond, and each phase a signpost
that opens the phase in a dialog. The builder stands where the work is and says what it is doing.
Three cards follow (what is being built now, what comes next, the next date due), and every phase
with its plans and steps is folded under them. A build's own page says where it lies on the road
(`phase 3 of 12 · plan 9 of 26`) and links back to it.

![The whole road of a series of builds](https://raw.githubusercontent.com/najdimhmd/lintel/main/docs/img/road.png)

```toml
title = "Shop"
goal = "Replace the old system, live on 4 July"
due = 2027-07-04

[[phase]]
title = "Prepare"
due = 2026-12-24
steps = [{title = "A copy of the old data", done = true}, {title = "Sample invoices", due = 2026-12-14}]

[[phase]]
title = "Core"
plans = ["a-core.toml", {file = "b-stock.toml", title = "Stock"}, {title = "Payments", milestones = 3}]
```

A plan is named by its file in the same folder, optionally with a title; a plan not written
yet is a title and a guessed number of milestones. A plan is matched to its build by the plan
path the build was started with. A build whose plan is in that folder but not on the road is
named under it, so the road cannot quietly fall out of date.

**One build.** A dark board with four parts and no sidebar.

- *The track.* The milestones in order, each with one chip per run (`B1`, `R1`, `B2`), and the
  final gate at the end when the plan has one. A build that finished before it had a gate says
  so and draws none.
- *The workshop.* A drawn room. Along the back wall stands one piece of furniture per kind of
  tool: a bookshelf (read and search tools), a plan board (`update_plan`) whose rows tick as
  the plan's steps are done, a desk with a monitor (edit and write), a terminal (`bash`) whose
  screen shows the command being run and how it ended, a test bench (`bash` running a test
  command) whose flasks turn green or red with the last result, and a window (`web_fetch`).
  In front runs a belt past five machines, one per step of a milestone (task, build, check,
  review, save), and the milestone's numbered parcel rides it to the step it is at. The builder
  and the reviewer are two characters. Each walks to the furniture its log says it is using
  this second, says what it is doing there, and goes back to its machine between runs; the
  other waits at its own. Every piece counts the calls made at it.
- *The feed.* The turns of the run in view: what the model said, each command and how it ended,
  and the moments the harness stepped in (context tidied, going in circles, a limit reached).
- *The cards.* The agent's plan, files touched, the done-check, the review, what waits for you,
  and the run itself. Each is one line; clicking it opens the whole of it in a dialog, so the
  board never fills with text. A machine on the belt opens the same dialogs. What an agent
  wrote is shown with its lists, bold and code as such.

**Any build again.** `Replay the build` plays a build from its logs: the workers walk the workshop
again turn by turn, the furniture is used, the checks and reviews land as they did. It can be paused,
moved with a slider, stepped a run at a time and played at up to 8×. `/p/BUILD#run:STAGE/NAME`
links to a run, `#replay` plays the build and `#replay:STAGE/NAME` plays it from that run.

The agents shown are the ones the harness starts: the builder, the reviewer, and the model calls
that write a summary. The harness's agent has no tool that starts another agent, so the page
shows none.

- It has one route that writes: an answer to the question a build asks now, left in that
  build's folder as `answer-ID.json` and never over an answer given first, refused on any other
  address than this computer's. Every file is opened by a name the page
  builds under the builds folder, one folder at a time, and no link below that folder is
  followed, also one that points back inside. Only plain files are read: a pipe or a device put
  where a file should be is not waited on. A log is taken in a piece at a time and only a run's
  latest 5,000 turns are kept, so a file of any size cannot fill memory. The one path it takes
  from a state file is the plan's, which it parses itself and never follows to a task file.
- What it cannot notice: a log rewritten in its middle that also grew. A log started again,
  shortened, or written over at the same length is read again from the start.
- It answers on this computer only. `--host` binds another address; there is no sign-in, so
  anyone who can reach that address can read every agent's steps, commands and file names. It
  answers to an address or to `localhost`; to be reached by a name, pass `--allow-host NAME`.
- `--root DIR` reads run folders kept somewhere else (a `--out` you chose, or a copy from another
  computer); `--port` and `--open` do what they say.
- A build shows as working while its run says so: `lintel project` keeps a small file,
  `alive.json`, fresh in the build's folder every two seconds and removes it when it ends, so a
  run that was killed shows as stopped within seconds. The state file is not touched for this.
  A run by an older harness that kept no such file counts as working while its log still moves.
- Whatever a file in a run folder holds, the page is told only numbers, words and yes-or-no
  where it expects them; a broken or half-written file costs that one detail, not the page.

## Harbor (SWE-Bench Verified, Terminal-Bench)

```bash
harbor run -d <dataset>@<version> --agent-import-path lintel_harness.integrations.harbor:HarnessAgent \
  -m claude-code/sonnet --ak tier=T4 --ak context_window=128k --ak planning=true
harbor run -p path/to/task --agent-import-path lintel_harness.integrations.harbor:HarnessAgent ...
```

Custom agents go through `--agent-import-path`; Harbor's `-a` accepts only its built-in agent
names. Dataset names and versions are listed at https://hub.harborframework.com/datasets. The
loop runs on the host and acts on Harbor's container through `environment.exec`, as in the
paper (an external agent). `-m anthropic/<model>`, `-m openrouter/<model>` or `--ak
api_base=<url>` select other backends. On 2026-11-25 a local task (`-p`) ran this way with
`claude-code/haiku`: reward 1.0, and tokens and cost were reported to Harbor.

## Where the paper is silent, or where this differs

- **Prompts** are written for this project. The system prompts, tool descriptions, reminders and
  judge prompts play the roles the paper describes and use none of its text, so a setting here
  is the paper's setting in design, not word for word, and its numbers will not match the
  paper's exactly.
- **Usable window** = context window − min(16,384, window/4) reserved for the reply; thresholds
  (0.6 / 0.85) and the recent window (0.3, ≥ 2 turns) are fractions of it.
- **Token counts** are estimated (chars/3.6), recalibrated after every call against the
  provider's reported prompt tokens.
- **Bulky** observations (eligible for M1) are those over 200 estimated tokens.
- **Emergency compaction**: if the protected recent window alone would overflow, managed tiers
  compact down to the two-turn floor, then everything but the newest turn, before declaring
  overflow (the paper reports zero overflows for managed tiers).
- **T3's summary wrapper** drops the "recallable via recall_event" sentence: T3 has no recall
  tool.
- **Claude models** bind thinking blocks to an unedited history. Elision and summarization edit
  history, so the harness strips thinking blocks whenever they do (and retries once with them
  stripped if the API still rejects a signature). Per-call plan reminders are sent as
  turn-scoped system messages (`clear_at`) where supported, which matches the paper's
  "injected each turn, not stored" without editing history; on other providers the reminder is
  appended to the newest message only.
- **The `claude-code` provider** replaces Claude Code's system prompt with the harness's,
  disables Claude Code's own tools, and takes tool calls as structured output (`--json-schema`)
  instead of native tool use. One Claude Code session is kept per agent run, so the transcript is
  cached from turn to turn. With `--no-sessions` each call is stateless and re-sends the transcript
  as one message; then only the system prompt and tool docs hit the prompt cache.
  Reported cost is Claude Code's API list-price equivalent (subscription runs consume quota, not
  money). Prompt size for calibration is the largest single request inside a `claude -p` call.
- **grep_text** uses ripgrep when present, else Python `re` locally or `grep -E` in containers.
- **Verification** never touches the agent's workspace. It copies it to a snapshot that drops
  `.git`, bytecode, special files and any symlink resolving outside it. It installs the hidden
  tests through directory descriptors, discarding anything the agent put on those paths. Then
  it runs a trusted runner (`eval/verify_runner.py`, `python3 -I -B`) that needs a nonce-tagged
  verdict, the exact hidden test count and an unmodified `unittest`. Statuses: `passed`, `failed`,
  `integrity_error`, `invalid_submission`, `timeout`, `verifier_error`. With `--env docker` it
  runs in a fresh container: no network, all capabilities dropped, your uid, hidden tests and
  runner mounted read-only. It never falls back to the host. With `--env local` it runs on this
  machine with a scrubbed environment (no API keys), but local mode is not a sandbox: the
  agent's own shell could read the hidden tests inside this package. The patch is taken through
  a git dir outside the workspace, so the agent's `.git/config` never runs.
- **Permissions** are a heuristic command classifier: a deny-list, an allow-list, and everything
  else asks. It is hardened against wrappers, subshells, process substitution, `eval`, option
  prefixes and config-driven execution. An allow-listed command still asks when:
  - it has `$(...)` or backticks inside double quotes;
  - its name is a path or `$var`;
  - it sets a variable (except `LC_*`, `LANG`, `TZ`, `TERM` and similar);
  - it uses a `<>` redirection;
  - it uses rg's `--pre`, `--hostname-bin`, `--hidden`, `-u`, `-L` or `--no-config`, or `file -C`.

  It is a guard rail for a cooperative agent, not a sandbox: with `--approval auto` on the
  host, prefer `--env docker`.
- **Sensitive files** follow one rule everywhere. A path is sensitive by its own name or by the
  target it resolves to.
  - `read_file` asks.
  - `grep_text` withholds hits from such files unless approved, on rg, Python and container grep.
  - bash asks when a reader names one literally or through a symlink, when a command has an
    unquoted glob, when `rg` searches a folder that holds one, hidden or not, or when a
    `git diff`, `git show` or `git log -p` would print one.
  - bash can still read secrets through commands that already ask (`python3`, `grep -r`,
    `find`), so approve those knowingly.
- **File writes** re-check the path and content after approval. They are atomic: a temp file is
  renamed over the target. Locally, every path component is opened with `O_NOFOLLOW` under the
  workspace root, so a file or folder swapped during approval cannot redirect a write, a
  hardlink is cut rather than written through, and a pipe is refused. In containers, every write
  walks down from the workspace root one checked folder at a time (`cd -P` plus `pwd -P`).
  Docker writes go in a single call through stdin. Harbor, which has no stdin, writes in chunks,
  and each chunk re-checks the folder and the temp file.
- **Thinking blocks** are stripped only from turns after the first edited position, and a second
  cache breakpoint sits at the end of the compactable region, so elision keeps both earlier
  reasoning and the cached prefix.
- **Costs**: Claude at first-party rates (Haiku 5.5's above-100K tier included; fallback turns
  priced at the serving model); the paper's models at the paper's flat OpenRouter rates unless
  `--price-input/--price-output` override them.

- **Limits** (not from the paper):
  - `--run-max-cost` stops a run before its next model or summary call, and before a backend's
    own retry (counting what that call has billed so far). It needs known prices; failed
    billable attempts are charged.
  - Every cap must be a finite amount above 0; `nan`, `inf`, 0 and negatives are rejected.
  - A capped run stops as soon as its own spend is uncertain. A cap can't be enforced on an
    unknown total.
  - The harness owns all retries (the SDKs' own retries are off):
    - It retries HTTP 408/409/429/5xx and dropped connections up to 4 times, with backoff
      inside the deadline.
    - Each retry first passes the run and suite budget checks.
    - A connection that dropped after it was established may have been billed, so the cost is
      flagged as a lower bound.
  - `--price-input` and `--price-output` must be given together.
  - A request served by a model with no known price leaves the cost open. It is not charged
    at the requested model's price.
  - Every `eval` takes the `--out` dir's `budget.lock`. Uncapped evals share it; a budgeted
    one needs it alone, so all spend is counted against one cap. A clash is refused.
  - Token counters must be non-negative integers; anything else leaves the cost open.
    - Multi-model `claude -p` replies must add up to the aggregate usage.
    - A model whose summed prompts cross its long-prompt threshold can't be priced exactly.
  - Price lookup matches the exact model name, a `-YYYYMMDD` snapshot, `-latest`, or an
    `@platform` id, never a guessed prefix.
  - Cache writes with a 1-hour TTL are priced at 2× input (5-minute writes at 1.25×).
    `claude -p` uses the 1-hour TTL, so claude-code costs now equal Claude Code's own
    `total_cost_usd`. Before this fix they were 20–37% low.
  - When `claude -p` sums several internal requests and the total crosses a long-prompt
    tier, the cost is exact only if the lower tier is proven. Proof comes from a full
    per-request breakdown, or from Claude Code's own total. Otherwise it's a lower bound.
  - Reports and budgets use the same rule: a cost is exact only with `cost_complete: true`
    and a valid amount. Rows from older versions show as lower bounds.
  - Pricing:
    - Each billed request is priced on its own tier, even when several are merged into one
      usage (`claude -p` retries and its internal iterations).
    - Summaries are priced at the model that served them.
    - Prices you give with `--price-input/--price-output` are kept whatever model name the
      server reports.
  - `--deadline` stops a run. It also cuts the timeouts of bash, `web_fetch` (the whole fetch,
    lookup included), the Python fallback search (run in a separate, killable process),
    `claude -p` and the Anthropic/OpenAI SDK requests (remaining time and no retries). Anthropic
    streams are checked between events and closed at the deadline; OpenAI requests are abandoned
    at the deadline.
  - `--max-calls-per-turn` skips extra calls beyond the cap.
  - `eval --max-cost` caps the suite. It needs known prices.
    - It counts spend already recorded for the same experiments, so a resume cannot reset it.
    - It also counts runs that crashed before their row landed, found by each run's
      `attempt.json`. A run another process is still running counts as unknown spend.
    - Spend is counted live: finished runs plus the cost so far of runs still going.
    - Once the cap is reached, or any spend is unknown, no new run starts. Runs already going
      stop before their next request, or before a `claude -p` retry, with stop reason
      `suite_budget`.
    - A `suite_budget` run is not an outcome. Reports leave it out, and a resume re-runs it.
    - A run can still overshoot by the request it has in flight.
- **Robustness:**
  - Config numbers are validated when the config is built.
  - An exception inside the agent loop still ends with a `result.json`, the usage so far, and
    stop reason `error`. An `Agent` runs once. In `eval`, a failure while verifying or saving
    artifacts keeps the agent's row, with `verify_status: verifier_error`. Such rows are retried
    on resume.
  - Write errors in the run log or the recall store are recorded and do not stop the run. JSON
    files are written atomically. A hard kill (SIGKILL, power loss) can still lose the last
    events.
  - Rows from before experiment identities existed are never treated as finished, so an old
    `--out` re-runs them.
  - `lintel run` claims a fresh run directory, and refuses an explicit `--run-dir` that already
    holds a run.
  - Shell output is capped at about 64 KB per stream (the start and end are kept), and a detached
    child holding the pipe can no longer block a command.
  - In Docker, a timeout also kills the command inside the container through a tag in its
    environment.
  - Read-before-write follows the paper: a read is `full_read=True` when it asks for every line
    (offset 1 and a limit covering the file), even if the output is cut by the character
    budget. The harness also tracks which lines were actually shown:
    - `edit_file` may only replace shown lines;
    - `write_file(overwrite=true)` needs every line shown;
    - the cut-off note says which lines were not shown and suggests a targeted read;
    - a read only counts from the agent's next step, after its output has actually reached the
      model, so one response cannot read and overwrite the same file;
    - chunked reads add to the seen lines but never become the paper's full read.
- **`claude-code` backend:**
  - It passes the per-turn output limit as `CLAUDE_CODE_MAX_OUTPUT_TOKENS`.
  - A reply cut at that limit is reported as `max_tokens`, and its calls are not run.
  - Usage from failed CLI attempts is kept.
  - It is labelled `paper_equivalent: false` (structured output, no sampling control), and
    `report` says so.
- **`web_fetch`:**
  - It runs on the host, but follows the environment's network policy: none without network, and
    no host-only addresses (loopback, private, link-local) for container environments.
  - Each redirect hop is re-checked.
  - The whole download has a deadline, and the connection goes to the addresses that were
    checked (no DNS rebinding).
- **Judge:**
  - Groups are per model.
  - A missing or invalid label is retried once, then the run counts as an annotation failure
    (shown as labeled/runs), never as a default code.

- **Known limits:**
  - Some failures leave a request's charge unknown:
    - a hard kill or an interrupt mid-request;
    - `claude -p` output that is not a JSON object;
    - any other crash during a request;
    - a run log that is missing or damaged.
    That charge can't be known. The cost is then flagged as a lower bound (`cost_unknown` /
    `cost_complete: false`).
    - The report prints such costs as `≥$x`; unknown charges count as zero in that mean.
    - A budgeted suite or project stops rather than spend against an unknown total.
    - Project recovery runs before `--redo`, so a redo can't erase a crashed attempt's cost.
  - Shell path checks can't fully isolate file writes from a hostile process running at the
    same time in the same filesystem. In Docker the damage stays in the container; only real
    isolation removes it.
  - With a 32k window, a model that reads several large files in one turn can exceed the window
    in that single turn, and that turn's output can't be trimmed (the paper's rule). Seen on
    2026-11-25: Haiku on `term-log-report` overflowed in 4 of 4 runs at T4/32k, but passes at
    T4/128k.

## Tests

```bash
.venv/bin/python -m pytest -q
```

Covers every tool and error mode, the permission classifier, all five tiers, the agent loop
(parallel batches, stuck detection, truncation, stop reasons), exact request payloads for both
providers (mocked HTTP), the shell-only environment used for containers, the Harbor adapter, the
judges and stats, and every built-in task (fails as shipped, passes with a reference solution).
`scripts/build_tasks.py` regenerates the task suite deterministically.

`tests/test_ask_stress.py` asks a build's questions many times over and answers them from the
terminal and the watch page at random moments, checking every time that a yes comes only from a
yes to that question, that a no given first holds, and that no answer is lost. It runs 40 rounds
by default; `LINTEL_STRESS=1000` runs a long one, and `LINTEL_STRESS_SEED` replays a failure
with the seed it printed.

## Licence and what is not ours

The code, the prompts and the drawings are under the Apache License 2.0 (see `LICENSE`). One thing
in the repository is other people's work and keeps its own terms:

- **The fonts in `kit/fonts/`** are Noto Sans Arabic, under the SIL Open Font License 1.1, whose
  full text is in `kit/fonts/LICENSE.txt`.

The design of the agent loop, and the labels its trajectory analysis uses, come from *An Empirical
Study of Harness Design for Coding Agents* (Fan, Zhang, Ma, Hu, Wang, Song, Liu, Zamani and Wang,
arXiv 2609.20804). No text of the paper is included.

