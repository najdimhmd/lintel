# Rules for replacing a system

These apply when the app takes over from a system the client still runs.

## The old system's data is the judge
- Feed the old system's source documents through the new system's own rules, by the same commands the screens use,
  and compare the results per document. Totals alone hide errors that cancel.
- Before building, sort every kind of record into three tiers:
  - copied as is: what a person decided (opening and manual entries, which payment paid which invoice, prices
    charged, counted quantities, issued numbers and issued documents);
  - recomputed, and must match;
  - recomputed, and explained: anything that depends on the old system's internal order of events.
- A difference is listed with a reason from a short list a person approved. It is never posted away to make totals
  agree.
- A document the old system accepted and the new one refuses goes on its own list. It is a finding, not something
  to code around.
- Read every behaviour from the old system's own data and field lists, for the version in use. Memory of how an
  older version worked is a guess.

## The wide copy
- Keep a second, wider copy of the old system in its own tables, apart from anything a running app reads: every
  stored field of each model the replacement needs, except files, lists of children (read the child model
  instead) and any field whose name looks like a key, token or password.
- While the data is small, read each model whole every night, paged by id. An old system recomputes stored
  figures without changing a row's write date, so "only what changed" misses them. Find deletions inside each
  page's id range, so memory stays one page.
- The first run is checked against the old system's own figures the same day: record counts per model, debits
  equal to credits, and the balance of every account equal to the old system's trial balance.
- A model the reading account is refused is reported that day, with the exact access to ask for. It is never
  left out silently.

## Keeping the judge honest
- Hold part of the history back. The builder works on a copy frozen at a date; what came after must match with no
  code change.
- Add made-up data with planted answers for what history never exercised, and keep a table of each rule against
  the number of real documents that exercise it.
- The comparer and its tests are protected from the builder.
- The copy given to builders has names as codes and no contact details or free text, is scanned for leaks before
  first use, and lives outside the repository.
- Replay proves arithmetic only. Screens, permissions, printing and two people saving at once need their own
  tests, and real staff on a sandbox early.

- A rerun compares what was replayed before with the source as it is now. A source record that has vanished, or
  that now falls under a skip, is reported and what it posted is undone or refused; counting it as both posted
  and skipped is a wrong report. A report over the replay counts everything the replay posted from the
  records it covers: an entry whose source record was withdrawn is listed under a kind of its own and stays in
  the totals.
- A refusal that depends only on the source and the settings is made before the first write of a run, whichever
  kind of record raises it. A check that first runs when its kind is reached can leave the earlier kinds committed.
- The judge reads the source with its own parser. When the judge and the code share one, neither sees what it
  loses (a quantity that passed through a float, say); one planted case with digits a float cannot hold shows it.
- Keep the order inside a day when a later rule will need it (first in, first out); a replay that keeps only the
  date cannot be asked for it afterwards.

## Shadow, then switch
- Run the comparison nightly on live data until the switch, on documents in a final state only, and find deletions
  by comparing sets of ids. Staff never enter anything twice.
- Never write to the old system. The way back after the switch is therefore re-keying: say how many days that is
  realistic for, print a pack to re-key from, and hold a second go or no-go inside that window.
- Opening figures are provisional, because the old books keep changing for weeks after the switch. The import can
  be run again and brings later changes across as adjustments.
- Rehearse the switch on a copy, timed, more than once, including the first day's printing and numbering.
