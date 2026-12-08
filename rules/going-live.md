# Going-live rules

These apply to anything a build produces that will run on a server. Rules for one kind of app are packs
beside this file; a plan names the ones it needs in `rules_files`, as `pack:NAME`:
`erp-reader` (an app that reads a client's ERP), `outside-data` (feeds and sources on the web),
`system-of-record` (the app is where the business keeps its books) and `replacing-a-system`.

## Compose and containers
- Every service has a restart policy, a memory limit and a health check where it serves requests.
- Container logs are capped (json-file, 10 MB, 3 files). Uncapped logs fill the disk.
- A `backup` service dumps the database every night to its own volume and keeps two weeks. Say in a comment that an
  off-server copy is still needed.
- Secrets are split by service. The process that faces the web gets no secret it does not use: no ERP key, no tunnel
  token, no database superuser. If a web page needs an AI model, the web process gets a separate, spend-capped key under
  its own variable name, never the key the batch jobs use.
- The database is prepared at start (missing tables and columns added), so a deploy never needs a manual migration step
  for additive changes.

## Configuration
- Every setting is in `.env.example` with one line saying what it is for. The real `.env` is mode 600 and never committed.
- A demo or sample-data mode is one switch, off by default, and the code never mixes sample and real data in one database.
- Per-person limits on anything that costs money per use (AI questions per day), shown to the person as what is left.

## Deploys, reviews and long jobs
- A key pasted into a chat goes into the OS keychain at once and is read from there; it never sits in a file, a log or
  a command again, and is replaced once the proper read-only user exists.
- A review on real data happens on a private copy of the app reached through an SSH tunnel while the public address
  still has client users; switch the public site only after that review.
- The backup dumps every database, each to its own file, not only the one named in the settings.
- Review a release on real data from its own image: build it in a separate folder under its own tag, run it as a private
  copy behind an SSH tunnel, and only then rebuild and restart the live services. The private copy works on a copy of
  the database: a review that saves something, or a start that prepares the schema, must not touch live records. Only
  an app that cannot write to its database may be reviewed on the live one. The live site is never restarted for a
  review.
- Do not redeploy while a long job runs inside the container the deploy replaces; wait for it, then deploy.
- Start a job of more than a minute on the server detached (it writes its own log), not over a held remote session: a
  dropped connection then reports a failure the job never had. Judge it by what it stored, not by the session's exit code.
  Wait for it by the line its log ends with (or a file it writes last), never by a process search: `pgrep -f name` sent
  over ssh finds its own command line and reports the job running forever.

## Data and tests
- What leaves for the model is scrubbed as a whole, not field by field: names to codes, and emails, VAT numbers and
  phone numbers in any shape (with or without a country code, brackets, dashes, the books' own numbers however
  written). Figures and dates must survive the scrub; test both.
- Translations live in one dictionary: a key written twice silently keeps the later text. A test parses the file and
  refuses duplicate keys.
- A test that writes into a database shared by other tests takes its own copy first.
- Every threshold in a rule (alerts, checks) is tested at the threshold, just under it, and in both directions.
- A starting list copied into the database carries a stable reference per shipped row with a unique constraint: two
  processes starting together cannot copy it twice, and code that points at a shipped row (a source tied to one
  company) still finds it after the owner renames it.
- Names the owner can edit are read per request, never held in a process-wide cache; saving an edit clears any cached
  page data built from them.
- The sample generator plants every case a feature must find and records it in its truth. Plant by swapping a value
  already drawn, never by drawing more, so every other record stays identical and older tests keep their numbers.
- The feature's test asserts it finds exactly the planted cases, on more than one seed: anything found beyond them is
  noise the rule must not raise.
- A test never types a figure from the sample data; it reads it from the generator's truth, so planting a new case
  does not break tests about something else.
- New kinds of sample record (supplier bills, bank balances) come from a generator seeded on its own, run after
  everything else, so every existing figure and truth stays the same.
- Tests that share one synced database copy it before writing anything, and never assume a table is empty that another
  test may have filled.

## Shell
- A test that compares the code's "today" with `date.today()` breaks in the hour when the laptop's date and the
  client's date differ. Tests take today from the same clock as the code (its own "today in the client's zone"), or
  pin it. Run the suite with `TZ=` set to the client's zone before calling a failure a regression.
- In zsh never name a loop variable `path`: it is the PATH array, and every command after it stops being found.
- `docker compose exec -T` reads the ssh session's stdin: when a file is piped in for a later step, give every other
  exec `</dev/null`, or the first one swallows the file.
- A one-off script run on a server that also serves users gets a time limit and low priority (`timeout`,
  `nice`), is tried first on a small copy, and does its heavy loops once per row, never per row times per word.
- Before stopping a process by name, check the tool exists where you run it and that the pattern cannot match
  the command doing the stopping; then list processes again to see it is gone.

## What the owner must be told before launch
List these in the hand-over, with their state: the credentials still missing, who may sign in, where backups go off the
server, what alerts exist (uptime, failed nightly job), where the code is hosted, the server's size against what the
jobs need, and any mapping to the client's real data that has only been tried on sample data.

## A way to look at it
- The project has one command that runs the app locally on sample data, signed in, with no external service
  (`scripts/preview.*` or the like). It also serves the UI kit's `audit.html` at `/_audit.html` and allows framing there;
  none of that exists in production.
- Pages carry an icon for the browser tab and the phone home screen.
