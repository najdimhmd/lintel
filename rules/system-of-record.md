# Rules for a system of record

These apply when the app is where the business enters and keeps its books, orders or stock, not a view of another
system. Where one differs from the going-live rules, this pack wins.

## Money and quantities
- Money is a whole number of the smallest coin from input to database to report; no float touches it. Rounding
  happens once, at a named place, and each such place has a test.
- Store quantity and value, and derive unit cost. A stored, rounded unit cost drifts.
- Every posting balances: the database itself refuses an entry whose debits and credits differ.
- A balance is a sum of the ledger, never a figure updated on the side. A cached total has a test that rebuilds it
  from the ledger and compares.

## Posted means final
- A posted document is never edited or deleted, by anyone, by any path. A correction is a new document that
  reverses it. The database enforces this (no update or delete on posted rows), not only the code.
- A document number is issued when the document is posted, in the same transaction, continuous within its series,
  and never reused. A test issues many at once and finds no gap and no repeat.
- A period can be locked, and nothing dated inside a locked period can be posted. Unlocking is a recorded act by a
  named role.

## Every write
- One document, one transaction: all of it is saved, or none.
- The server checks permission for that person and that record on every write. Each write path has a test that
  tries it without the permission and is refused.
- Every write records who, when, and the values before and after, in a log the app has no way to edit.
- Every write is safe to repeat: the client sends a key with each save, and a second save with the same key
  changes nothing. A slow network then retries safely; no entry is made while offline.
- When two people save the same thing at once, the second is told; nothing is lost silently. Stock and numbering
  take row locks, and a test runs them in parallel.
- A form post carries a cross-site token, and a request without one is refused.
- A test kills the process in the middle of a posting and finds nothing half-saved.
- "Written in this transaction" is never proven by a stored transaction number: the numbers start again after a
  dump and restore, and a later transaction can match an old row. A test restores a copy into a fresh server and
  finds a posted document still closed.
- Locks sorted inside one call give no order across a transaction that locks more than once (a check asked for
  early, then more lines). Writers that can overlap take one shared lock first, by every path: the app's and
  plain SQL. A test interleaves two such writers and neither is aborted.
- The code refuses only what the contract refuses. A cap on size or digits that the contract does not state is a
  defect; a cap that is wanted goes into the contract first, with its test.
- A check made at each write reads that record's own history, not everyone's. A test adds a large unrelated
  history and the same write costs about the same.

## The database
- Tests run on the same database engine and major version as production. The test session starts its own
  throwaway server (its own data folder and port, removed at the end); it never uses a shared one.
- Schema changes are numbered migrations, run forward on a copy of production data before a release. Adding
  missing columns at start is not enough here.
- Foreign keys, not-null and check constraints carry the rules the data must always obey; the code is the second
  line of defence.
- Business data lives in typed tables, never in a JSON blob.

- A rule the database enforces must hold for plain SQL in any isolation level. A trigger that sums rows or reads
  "the latest" row is wrong under an old snapshot: refuse such writes outside READ COMMITTED, or make both writers
  update one row so the conflict is real.
- A setting that is fixed "once used" needs a lock taken by the first use (a share lock on its row, from a trigger),
  or the change and the first use cross while neither can see the other.
- A command that locks several rows takes all of them at once, in id order, before it writes. Pair-by-pair locking
  deadlocks as soon as three people overlap.
- A deadlock or serialization failure never reaches the caller as a database error: one plain refusal, nothing kept,
  no silent second try.
- Guard every table against writes from an old snapshot, not a list of them: one statement-level trigger per
  table, given to each new table by the migration that creates it, and one test that walks whatever tables exist.
- A check that a parent "adds up to" its child rows needs the writers of those rows to take turns: an exclusive
  lock on the parent. Under a shared lock two writers each pass the check without seeing the other's change.
- What a draft captured from settings when it was saved (an account's type, a tax, a place) is checked again when
  it is posted, and the database holds the posted shape itself. A setting may change while nothing final uses it.
- A quantity or amount is refused when it does not fit, never rounded to fit: a column type that rounds what it
  is given hides the refusal. NaN and infinity are refused by name.
- A rule about running balances over dates is judged on every day from the document's date on, not only on its
  own day and the last one, and each document on its own even when one transaction writes several.
- A migration that adds state worked out from earlier rows (a running value, a balance) works it out for the
  rows already there or refuses to run over them. It never puts zero where the figure was not worked out.
- A test of the order locks are taken in holds one writer at a known step and reads from the database which
  lock the other waits for. Two lists typed into the test and compared prove nothing. A written note of the
  lock order names only locks the code takes today and says which code takes each. It is corrected in the commit
  that changes them.
- A read that promises to write nothing has a test that fails on any write, to any table, by any way in: not
  only on the tables its author thought of.
- Two settings that only work as a pair (a journal and the account it posts to) are checked as a pair by the
  database. When only the loader checks, a hand-written statement can set one without the other, and the next
  posting can then fail with an internal error where a refusal belongs.
- A rule keyed on row ids (above the last one judged, greater than zero, in id order) holds for ids a
  hand-written statement chooses, zero and out-of-order ones included, or the table refuses such ids.
- What a row copies from an earlier row (a reversal line's account and its value) comes from one original row,
  found by one rule. Two lookups in two orders can give one row's account with another row's value.
- A check on a parent that every child row triggers does not judge the same state twice: for rows written
  together it judges the parent once, and again only when rows changed since. A test writes a few hundred rows
  and counts the reads.

## Keeping it
- Backups can restore to any minute, with an encrypted copy off the server. A restore is rehearsed on a timer and
  timed; a backup that was never restored does not count.
- An issued document (the PDF that was sent) is stored as issued and never rendered again from today's data.
- Ledger, journals and documents can be exported for an auditor at any time.
- Legal requirements (how long records are kept, what an invoice must show, numbering, e-invoicing) are looked up
  in the regulator's own publications for the client's country and confirmed with the client's accountant. They
  are never written from memory.

## People
- Roles are settings, not code. Who may reverse a document, unlock a period, change bank details or change roles
  is explicit, and each such act is reported to the owner.
- Sign-in has a second factor, and sessions expire.
