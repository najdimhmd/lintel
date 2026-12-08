# Contributing

## Set up

```bash
uv venv --python 3.12 && uv pip install -e '.[dev]'
.venv/bin/python -m pytest -q        # about six minutes; the page tests need Chrome or Chromium and skip without it
.venv/bin/ruff check src tests
```

No test calls a model: providers are scripted (`lintel_harness.providers.scripted`). The tests that start a
container run only when Docker is running.

## What a change needs

- A test that fails without it. For a fix, say in the pull request how you saw it fail first.
- For anything on the watch pages (`src/lintel_harness/watch/static/`): look at it in a real browser at phone width and in
  both themes; a browser without a screen shows one frame, not how it moves. Every class name is checked against
  `room.css` and `buddy.css` before it is used, since a name the page already uses will take its layout.
- Nothing a build wrote reaches the page as markup, a style or a link: build nodes with `h()`, text with `rich()`.
- Test on a machine like CI's, not only like yours: most CI jobs have no ripgrep, and the macOS ones ask for
  reduced motion. Run the suite once without `rg` on `PATH` before a release. A page test that needs motion, or
  its absence, forces it with a browser flag (`--force-prefers-no-reduced-motion`, `--force-prefers-reduced-motion`).
- Comments are one line. What needs a paragraph goes in the commit message.
- Conventional commit subjects (`feat(watch): ...`, `fix(project): ...`), on a branch, never on `main`.

## Keep it generic

The harness builds any project. No client names, paths, brand colours or one project's figures in code, rules,
tests or the kit. A lesson learnt on one build goes into a rule pack (`rules/`) or `docs/leading-a-build.md` in
words that hold for the next build.

## Where things are

| Part | Where |
|---|---|
| The agent loop, tools, context tiers | `src/lintel_harness/agent.py`, `tools/`, `context/` |
| Building a project milestone by milestone | `src/lintel_harness/project.py` |
| The watch pages and what they read | `src/lintel_harness/watch/` |
| The UI kit a build starts from, and its layout audit | `kit/` |
| Rule packs given to builders and reviewers | `rules/` |
