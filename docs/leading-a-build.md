# Leading a build

`lintel project` builds what a plan asks, one milestone at a time, and stops when a check passes. How good the
result is depends on what the lead does before and after each run. This is the method that has held up on real
builds, a system of record and the replay of another system's history among them. Each line is here because
leaving it out cost a run.

## The loop

1. Write the contract: a short spec per plan, saying what is built, what is refused, and what is left for later.
2. Write the tests that judge it, and protect them (`protect = ["tests/**", "docs/spec/**"]`).
3. Have an outside reviewer read the protected tests alone, before any build.
4. Prove every done-check fails on the starting commit (`--prove-red`).
5. Run the plan unattended (`--yes --approval auto --wait-on-limit 30 --review-rounds 2`). `--yes` also approves
   every checkpoint: leave it out for a plan with milestones a person must look at.
6. Verify the result yourself, then have an outside reviewer read the whole of it.
7. Turn each real finding into a protected test in the next plan. Go to 1.

The builder never grades its own work: the lead writes the judge, the harness's reviewer reads every milestone,
and a reviewer from outside reads the tests before and the code after.

## Keeping the builder busy

Most of a long build's time is not the builder's. Measured on a 32-milestone build: about 27 hours building and
15 hours between plans, waiting for the lead; and within a milestone, most of the time waiting for tests.

- Make the tests run in parallel early, each worker with its own throwaway database, and say the command in the
  goal so the builder runs the suite that way too. On that build the suite went from about four minutes to one,
  and every done-check, every builder run of the suite and every review's re-run got the same.
- Write plans ahead, two at a time if you can, and queue them so the next starts when one passes (a short script
  that runs each plan, makes the next plan's branch, commits its contract and tests, runs `--prove-red`, then
  builds). An outside review of plan N's code goes into the plan after N+1 rather than holding N+1 back.
- A plan drafted before others were built goes stale under them. Before it runs: put its files on the current
  code, run the whole suite with them in, lint them with the current settings, and ask the outside reviewer only
  whether anything built since contradicts them. That check found a test that required a behaviour a later plan
  had removed, which no builder could have passed.
- A builder's test about its own plan's history (no protected file changed since the base commit) must name both
  ends of that plan. Compared with the working tree, it fails as soon as the next lead adds a contract.
- Within a milestone on that build, about half the time was tests, most of the rest the model's own calls, and
  the harness's own work about 2%. A milestone the reviewer sent back cost 25 to 45 minutes more (4 of 13), so
  the builder now sees the reviewer's list before it finishes. Running the review beside the done-check was
  tried on paper and dropped: reviewers wrote probe tests into the tree in 47 of 53 reviews, and the check
  would have run them.

## The contract and the plan

- A plan is about a dozen milestones at most. Chain plans in one repository for a bigger build: one run per
  repository at a time, strictly in order.
- Lay the chain out in a `roadmap.toml` beside the plans from the first plan on: every phase, the plans written
  and the ones not written yet with a guessed size, and the steps done by hand with their dates. Without it the
  watch page shows each plan as a build of its own, and the owner cannot tell how far along the whole is.
- Each spec ends with what later plans build, and the goal tells builders not to start on it.
- A plan that builds less than the research behind it recommended says so in a "left out" list, one line each.
- Give the plan a `notes_file` that builders keep for each other. Cap its length generously and say that a true
  note is shortened, never dropped: a tight cap makes builders delete notes that are still true.
- Name the rule packs the build needs in `rules_files` (`pack:system-of-record`, `pack:replacing-a-system`, ...).
  Check with `--dry-run` that no rules are cut.
- Give builders a folder that holds only the data they may see. Data held back to judge them is unreadable while
  builds run.
- Where the contract says what earlier code did, read the line that does it and say that: "the shortest text of
  the number" was in fact that text written out as a plain decimal, and a build to the wrong sentence passes.
- A promise that holds "however it is written" names the spellings it covers and is tested with one outside them:
  a whole number written with a decimal point is the same value and may still be different data to old code.
- A later spec that restates an earlier rule keeps the earlier rule's exceptions. Before handing it over, search the
  earlier specs and protected tests for the same subject: a sentence saying every line takes something from its
  original contradicted a kept test in which a line going the other way is valued afresh.

## Tests that judge

- A done-check fails today and passes only when the work is done. It never pipes the test runner into another
  command (`pytest | tail` returns the last command's status). A filter such as `pytest -k` applies to every file
  on its command line: run the filtered file and the others as two commands.
- A done-check that only repeats an earlier milestone's ground passes before any work. Give each milestone a test
  only its own work can satisfy.
- Prove a plan's checks in order, not only on today's code: apply a throwaway fix for the first milestone, see
  its check pass and the next one's still fail, and go on to the last. A later milestone's test that an earlier
  milestone's rule already turns green is named in its task, which says to run it first and build nothing for it.
- Run every new test on today's code and read why it fails. One that fails for a reason other than "not built
  yet" is wrong; so is one that already passes, unless it is a control.
- A test that passes today on purpose, to keep a coming fix from going wrong, is proven another way: plant the
  wrong version it guards against, see the earlier tests still pass and this one fail, and keep the planted
  version beside the plan. A reviewer's suggested test is often of this kind; run it before counting it as red.
- A test can fail today for the right reason and still be one no build can pass. A test of the judge itself is
  run once against a stand-in for the thing to be built, so it is seen passing before the plan starts.
- Check every worked figure with exact arithmetic. Builders cannot repair a protected test, so a wrong expected
  figure costs a milestone its attempts.
- A rule the database must hold is tested by plain SQL, with a valid control beside it. A test that goes through
  the app is passed by a guard that lives only in the app.
- Such a rule is tested through every statement that can break it, an insert as well as an update, on a fresh
  database at the newest revision. A test of the upgrade refusing old bad rows does not show the rule is held
  afterwards.
- "Nothing kept" is checked by comparing every row of every table before and after.
- A test of how two things are paired has at least two of each, with different values, written in the other
  order to their ids. With one of each, code that mixes them up passes. Each path that does the pairing gets
  such a test of its own.
- A check made cheaper, once for a transaction instead of once for a row, is tested with a right first item and
  a wrong later one. A check that judges only the first passes every test where the first is the wrong one.
- A promise to keep both an old system's text and its exact figure is tested with a value where the two part: a
  number a float holds exactly can still print rounded.
- A test that compares two dumps of a schema first removes what the dump tool writes anew each time. A newer
  client can add such lines (PostgreSQL 14.19 writes a random `\restrict` key), so a comparison that passes on
  the lead's machine fails on the next one.
- Run each check once on a machine like the one that will judge it: a clean container, without the optional
  tools the lead's machine happens to have. A check that passed only because a search tool was installed, or
  because the screen animates, fails on the first machine without them.
- A race is tested as a choreography, not a stress loop: hold one writer just before its commit, wait until the
  other session is blocked by it, release, and check the blocked write was refused for the rule and not for a
  timeout. Add a control that the same write is allowed when nothing conflicts.
- A test that everyone "finishes" under contention also listens for the database's conflict errors and requires
  none. A conflict injected once (a throwaway trigger raising its SQLSTATE) proves the command is not silently
  tried again.
- A test for a race starts its observers first and requires their observations to be non-empty: a subset check
  on an empty set passes anything.
- Never run a linter's autofix over protected tests. Lint only the files written this round.
- Say what a milestone must make true as `criteria` in the plan, one plain sentence each. The builder must name
  the test that proves each one and the reviewer must find and run it; a criterion no test would catch is sent
  back. Criteria do not replace the done-check: they say in words what it has to cover.
- Each milestone is judged alone, so a later one can break an earlier one and still be committed. The plan's
  final gate runs every done-check again on the finished work; leave `recheck` on. Give the plan `final`
  commands as well: the golden tests, with answers known in advance, over data no builder was shown. Builders
  are told a gate exists and never what it runs. Prove with `--prove-red` that each `final` command fails today.
  A `final` that only guards what already works (a replay that must keep matching) passes today and is
  refused; put the plan's own new tests in the same command, so it fails now and the gate holds both.
- A `final` that opens up data the builders must not see, and closes it after, closes it in a trap on EXIT and
  TERM: a check that runs too long gets SIGTERM and 10 seconds before the kill. A kill cannot be trapped, so
  whatever runs the plans closes that data again before and after each one too.
- The gate judges a commit. Fix a failed gate by hand only with a commit: with uncommitted changes the run is
  refused (exit 4) instead of judging files no commit holds. A `final` command must not commit, switch branch or
  touch git config; one that does fails the gate. Ignored files that were there before are not put back between
  checks, so a check that needs a clean scratch file makes its own.
- A fix made after a review is reviewed again. The second outside review of one feature found eighteen defects in
  work whose first review had found sixteen, several of them in the fixes themselves.

## The outside review of the tests

Ask for five things: a wrong expected figure, a clash with an earlier test, a test that fails at random, a test
a wrong build would pass, and a place where the test silently picks one reading of the spec. Fix each finding in
the test or the contract, then run the changed tests on today's code again.

## When another system's data is the judge

- Write the judge yourself and prove it before the build: a small planted copy with hand-worked answers, then a
  throwaway stand-in of the thing to be built that passes it, then the same judge on real data. The stand-in
  shows in minutes what the contract lacks.
- The judge decides from the old system's data alone what may be skipped and why. The builder's report must
  equal it; a builder never names its own exceptions.
- The judge and the command it judges agree on what a value can be. If the command refuses a seventh decimal,
  the judge calls such a document a skip, or the two contracts cannot both be met.
- A figure the old system holds "as of the read" cannot judge a copy trimmed to an earlier date. Check it once on
  an untrimmed copy, then judge trimmed copies from the documents alone.
- Hold part of the history back. What came after the builders' copy must match with no code change.

## During and after a run

- A milestone is committed only after a finished review. With `--review-rounds 2` the fix made after a review is
  reviewed too; the fix after the last allowed round is seen by the done-check only. The log says so and
  `--notes` lists it: read those fixes yourself before building on them.
- A passing check is not proof of quality. Read `--notes` at every checkpoint: the "left for you" items are real
  findings the reviewer could not or should not decide alone.
- Leave room on the disk. Checks that start their own databases need several gigabytes while they run and give
  them back at the end, so the free space after a run says nothing about the peak. A check that runs out of disk
  stops the run; free space and run the same command again.
- When a milestone fails every attempt, read the builder's last words in the log first. A builder that says a
  protected test cannot be passed is often right.
- When a protected test was wrong, commit the corrected test alone (`git commit --only <path>`; the builder's
  work stays in the tree) and run the same command again with `--keep-commits`. The milestone continues from your
  commit. Without the flag the run refuses and lists the new commits, so one you did not make is seen.
- After a crash or a restart during a review, the run may stop and name files the reviewer left behind. Put the
  builder's work back with the command it gives; never pass `--keep-tree` for a change you did not make. On one
  build the reviewer had replaced a lock call with `pass` when the machine restarted.
- After the run: confirm the protected files are unchanged since your commit, run the whole suite yourself, run
  the judge on data the builders never saw, then give the whole result to the outside reviewer.
- The agent has no eyes. For a milestone that changes a screen, put the layout audit in the done-check, give the
  milestone a `preview` command and make it a checkpoint; run without `--yes` and look at the screenshots before
  approving.

## What to keep

Every lesson a build teaches goes back where the next build will meet it: a rule in a pack if a builder must
follow it, a line here if the lead must, and a check in the harness itself whenever a check can replace a rule.
Write each one for any project: no client's name, paths, colours, trade terms or figures.
