# Changelog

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
