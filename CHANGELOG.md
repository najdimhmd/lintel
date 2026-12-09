# Changelog

## 0.1.3 (2026-12-09)

- Fixed: a review cut off by a crash or a restart left its edits in the working tree (reviewers change code to see
  whether the tests notice), and the next builder pass started from them. The builder's work is now recorded when
  a review starts, and the record is let go only once that work is back in the tree. The harness puts it back
  itself only on the review's own branch and history; otherwise the record stays and the next run looks first.
  That run asks you to switch back if the branch changed, and to say whether commits made since are yours
  (`--keep-commits`) before it decides anything. It then compares the tree, new files and files behind an index
  mark included, with the builder's work plus those commits, file by file and byte for byte. It goes on only when
  they are the same; otherwise it stops, names the files and gives the commands that put the builder's work back.
  `--keep-tree` says the changes are yours. A review that ends in an error is put back at once; each review is
  counted once. Each review holds the builder's work under its own ref in `refs/harness/reviews/` until then, so `git gc`
  cannot take it, from any worktree. The
  check sees files outside a sparse checkout, a submodule moved to another commit and a repository made inside the
  tree, never starts git inside a submodule, and refuses a merge where one side has a file and the other a folder.
  Names with odd bytes are kept exactly and written so a shell reads them back. A repository made inside a folder
  the builder tracks is found too. Every git command the harness prints for you to run carries
  `-c core.fsmonitor=false -c core.hooksPath=/dev/null`, so nothing a reviewer planted runs when you follow it.
  Your own `diff.submodule` and `color.ui` settings no longer change what the harness reads, and a committed link
  to a folder is not taken for a repository the agent made.
- `.git/hooks` is now part of the git settings a run watches: a build step that installs hooks (`pre-commit install`,
  for example) stops the run until you look and start it again with `--trust-git-config`. `git gc` no longer trips
  that check (it rewrote `.git/info/refs`, which git never reads).
- Fixed: a protected file moved out of its protected folder, and edited on the way, was not seen (git reported only
  the new name), so the move was committed. Both names are now compared, and the file is put back.
- `docs/leading-a-build.md`: a `final` that only guards what already works passes before any work and is refused
  by `--prove-red`; put the plan's own new tests in the same command.
- The browser tests start a headless Chrome that hangs on a busy machine once more before failing.
- A check that runs past its time limit is sent SIGTERM and given up to 10 seconds, until all it started has ended,
  before it is killed, so a cleanup trap in it (closing files it opened up, stopping what it started) gets to run.
  With `--env docker`, and when you stop a run with Ctrl-C, a check is still killed at once.

## 0.1.2 (2026-12-09)

- The builder is shown the reviewer's general checks in the same words (one list; the screen check stays with the
  reviewer, whose prompt is unchanged), so it can find those defects before a review sends the milestone back.
  It is told its work is not committed until a reviewer has read it only when that is so: not with
  `--no-review`, `review = false`, or once `--review-rounds` are used up.
- A dry run counts review rounds as a run does and carries pending findings into the prompt it shows; a milestone
  waiting at its checkpoint is shown as waiting, not given a builder prompt.
- `docs/leading-a-build.md` gives the measured split of a milestone's time, and why the review does not run beside
  the done-check.

## 0.1.1 (2026-12-08)

- Tool calls are approved by default (`--approval auto`); the deny-list still applies. `interactive` asks first.
- A build's question (a checkpoint, or a tool call under `--approval interactive`) shows on the watch page as well
  as in the terminal: a dialog with its answer buttons, a flag in the tab's title, a list of waiting builds on the
  first page and an optional browser notification. The first answer counts, and a build with no terminal waits for
  the page. Answers are taken only on this computer, with a token, for the question asked now.
- `kind` in a plan says what it builds (`site`, `store`, `portfolio`, `app`, `game`, `dashboard`, `books`, `api`,
  `cli`) and brings rule packs for it; eight new packs ship in `rules/`. `design` says how the screens should look.
- The UI kit is a choice, not the default: a project with screens gets its own look and the layout audit alone, in
  `ui-audit/`. `kind = "dashboard"` or `"books"`, `kit = true` or `--kit` bring the kit.
- A check that fails because the disk filled up stops the run and says so, instead of failing the work or sending the
  builder to fix it. It is believed only when the system says so and free space was seen running out.
- A stress test answers a build's questions from the terminal and the page at random moments, hundreds of times.
- Fixed: on Linux the terminal could not be opened (Python refuses `r+` on a file it cannot seek), so
  `--approval interactive` denied every request and checkpoints were never asked there. The terminal is now
  read and written directly.

## 0.1.0 (2026-12-08)

- The agent loop of arXiv 2609.20804 with planning on or off, the full tool set or bash only, and context tiers
  T0 to T4, on Claude (subscription or API key), OpenRouter and any OpenAI-compatible server.
- `lintel eval`: the paper's protocol over the built-in tasks, and a Harbor adapter for SWE-Bench Verified and
  Terminal-Bench.
- `lintel project`: a plan built milestone by milestone, each with a done-check, an independent review, protected
  paths, acceptance criteria, a final gate, rule packs, resumable state and waiting at usage limits.
- `lintel watch`: a store room of every build and a workshop for one build, live or replayed from its logs. The
  log follows new turns only while it is read at its end, and the replay controls show only during a replay.
- The whole road: a `roadmap.toml` beside a series of plans draws it on the first page as one road through a small
  land, with a signpost per phase, a stone per milestone and the builder where the work stands; cards say what is
  built now, what comes next and the next date due, and every phase and plan is folded underneath.
- `lintel setup`: a short welcome in the terminal that asks what does the thinking, the model, a key when one is
  needed and an optional file of house rules, saves them for your account alone, and shows how to open the watch
  page. The settings file's provider and model now set the commands' defaults.
- A UI kit with a phone layout audit, and rule packs: going-live, system-of-record, replacing-a-system,
  erp-reader, outside-data, ui.
