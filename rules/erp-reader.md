# Rules for an app that reads a client's ERP

These apply when the app reads a client's ERP or accounting system and shows figures from it.

## Reading the ERP
- Ask the ERP's partner for a dedicated API user that can only read, sees all records (not "own documents only") and
  all companies, with the exact list of what it must read. An API key carries every right of its user; a key made on
  an ordinary user is a key that can edit and delete.
- A computed field (an account balance) changes without a new write date: re-read that model whole on every sync.
- A model the read-only user may not be allowed to see is optional: the sync goes on without it, says so in its result,
  and the page that needs it says the figure is not read yet.
- ERP versions rename and drop fields (Odoo 19: line units, unit factors, purchase units, scrap flags, archived
  accounts). Before the first real sync, read the server's field list and the user's groups with the key (read-only),
  map renamed fields at the sync to the names the calculations know, and make the test ERP serve the newest version the
  way the real one does. A key whose user is an administrator anywhere is reported and replaced, however read-only the
  app's own client is.
- A field added to a model the sync reads by write date never reaches the rows stored before it. Each complete read
  of a model records the fields it asked for (only once the read has finished); a model now asked for a field outside
  them is read whole again. Checking one stored row instead misses a read that broke halfway.
- A figure that needs an optional model trusts it only when the newest sync finished cleanly and says it read that
  model, never because rows are there: a model that became unreadable, or a sync that failed after the ledger but
  before the matches, leaves old rows beside new ones and gives wrong figures that look exact.
- Money from invoice records is in the invoice's currency; sum the company-currency signed field (Odoo:
  amount_residual_signed), never amount_residual, when the ledger itself is not there.
- Ageing follows the report the client's accountant already makes, not a default. Ask for one and copy its shape: days
  past due, or what is open at a month end by the calendar month it was billed, in that report's own columns and
  grouping. A past month end comes out as it stood from the ERP's payment matches and their dates (Odoo:
  account.partial.reconcile, max_date). Opening balances carried in as one lump per partner have no months of their
  own: take the split from the accountant's last report, by account number; an account that report did not split is
  marked, never guessed.
- Before an app replaces a report the accountant makes, rebuild one of them from the ERP and compare account by account.
  What still differs is listed for the accountant to explain; the app never bends a figure to match the report.
- Which old balance a payment on an opening lump clears is the accountant's policy, and the ERP cannot know it: oldest
  first, or the old invoice the payment equals to the smallest coin. Ask which, have the owner confirm it, and check it
  against the next month's report; until then keep each month's report as the split for its own month end. Expect the
  same kinds of difference each month, and list them by kind: partners on both sides that the report nets or leaves
  out, suppliers paid in advance that it leaves out, and money under another number.
- A partner who is both customer and supplier is two balances in the ERP and often one net figure in the accountant's
  report. That is right where the two settle by offset, and the ERP holds no record of such an agreement. The app
  keeps a per-partner "settles by offset" mark set by the owner, shows marked partners net, and until the owner has
  answered shows both sides and asks once. The same goes for a related company the accountant leaves out on purpose.
- The ERP key lives in one small guard service and nowhere else. The sync reaches the ERP through it with a placeholder
  key; the guard adds the real key only to read calls (one URL per call, method on an allow-list) and refuses
  everything else before it leaves, whatever key the caller sends. Even a bug, or code added later, cannot write.
  Prove it on the server once: a write from the sync job is refused and logged, and a full sync passes through.
- Every sync stores how many ERP calls it sent, by method, and one command lists them across runs with "only reads:
  true", so the owner can show later that the app never changed anything.
- Before the client sees real figures, check every computed figure against the ERP's own, read through the guard:
  stock on hand against the product's own quantity, what customers and suppliers owe against the receivable and
  payable accounts' balances, bank and cash against the cash accounts. Equal to the whole currency unit, or explained.
- What is owed comes from the open ledger lines (receivable and payable), not from open invoices: opening balances are
  no invoices, and payments are often recorded without being matched. A partner's unmatched payments pay their oldest
  items first; bills already past due stand apart in a cash projection. Slow payers are measured by days of billing
  still unpaid when matched payments are thin.
- Stock that arrived by an inventory count before the first real move is opening stock, not a gain; show how stock
  opened, came in, was used, came back and was corrected, so the bottom line can be followed.
- Read the client's own structure from a mapping file (product lines by category and name, raw materials by unit and
  name, customer types by tag) and keep the sample's structure working beside it. Weights may be based on grams.
- Before telling the owner that their books are wrong, prove it on the ledger. A payment linked to no invoice may be
  matched to an opening balance (debt carried in from before the books start), which is correct; only a receivable line
  still open with a negative amount is a payment matched to nothing. Count both, and say which one it is.
- A figure estimated from what a customer owes counts their old debt as slow paying. Keep such estimates on their own
  page, marked as estimates; never make one a headline action.
- Warn that a figure may be off only when the cause is material (for unmatched payments: at least 1% of what is overdue);
  a warning shown for a trivial amount teaches the owner to ignore warnings.
- Prices across customers: compare each product only in its usual unit, give each customer one vote on the usual
  price (one customer with many lines must not set it), and leave out small buyers. Ask the owner, never claim a
  loss: a different price may be an agreed contract. A price at a fifth of the usual or five times it is most likely
  mis-keyed; the owner's "wrong" goes to the accountant's list.
- A product without a cost in the ERP can be costed from its bill of materials at the raw material price actually
  paid (received purchase lines, last 90 days). Say it is materials only; keep listing the missing cost for the
  accountant.
- A payment is counted once: it goes, in date order, to the promise due first that it can still count toward. Only
  accepted payments count (not draft, cancelled or rejected), and none dated after today.

## Differences and questions for the client's people
These apply to any list of differences the app shows or exports, and to any sheet of questions sent to a client's
staff.
- Show the list to the owner before anyone else sees it. What the owner already knows (a related company, an offset
  agreement, an agreed price) is taken out and stored as a known item with the date and who said it, and is never
  raised again; the page says how many known items it is leaving out.
- Know who will read it before writing a word. Write about the report, never to its author ("the original report",
  not "your report"), because the reader is often someone else. People on the client's side are trusted differently:
  what one may see is not automatically right for another.
- One sheet. Each row reads on its own: who (customer or supplier, the name as their report prints it, the name as
  the ERP holds it, the account number), one plain sentence saying what each side shows, the amount the two are
  apart, one question, and an empty answer column.
- Plain words. No "netted", "matched", "opening entry" or "reconciled"; say "shows only the difference", "set
  against", "the balance from before the start date". If the question depends on a term (an offset agreement), the
  sentence says what it means.
- Group rows by kind of difference, the kind with the most money apart first. Each group's heading carries its
  total, and that total is the sum of its rows; the builder checks it.
- The amount column holds money that truly differs between the two sides, and nothing else. Where the totals agree
  (a net figure against two sides, the same balance in other months) the cell says so in words. A large number in
  that column for a row where nothing is missing sends the reader looking for a loss that is not there.
- A row where both sides agree is not a question. If it is there only to show a rule is applied unevenly, fold it
  into one row that asks about the rule.
- Leave small differences out (under a stated amount) and say in the hand-over how many and how much.
- The sheet is built by a script kept in the project, not typed. The script takes every figure from the ERP read and
  from the parsed report, and fails if a figure in a sentence is not one of them. A translated copy is built from the
  same rows, and the script checks that each translated sentence holds exactly the numbers and dates of the original.
- Read the ERP again on the day the sheet goes out and print that date on it. Before trusting an older read, list what
  was created or edited since (entries, payments, matches, partners) and whether any of it is dated on or before the
  cut-off; say what changed. The ERP's own change log tells an edit of an amount from a tick in a "reviewed" box.
- Ledger hygiene belongs on the same list: receivable or payable lines with no partner, a purchase bill under a
  customer's number, one account number on two partners, a partner with no number. Search the report for the same
  amount under another number before calling it missing.
- Names of people and companies go from the ERP and the report straight into the file. They are never printed to a
  log or a terminal, and a preview made for checking the layout has them masked.

## Figures read from a customer's habits
- A habit ("buys this on every order") is read at a 95% lower confidence bound on its share of the customer's orders
  (Wilson), never the raw count: across hundreds of customer and item pairs, short lucky runs otherwise look like
  habits, and their ends look like losses.
- A habit counts as broken only when chance no longer explains the gap: (1 − share) to the power of the orders placed
  without it is under 1%, there were at least three such orders, and more time has passed than the usual gap. A
  customer who stopped ordering altogether is a reorder call, not a lost item.
- A fall in amount counts only when it is beyond the item's own swings (a one-sided test against its spread per order),
  compares rates per day rather than per order, and the rest of that customer's buying held up; otherwise it is the
  season or a smaller customer.
- A move to another of our own items of the same kind is not a loss, and an item we no longer sell cannot be lost.
- Show what each loss was worth a month, what has been missed since, our own price before and after, and what rivals
  did in that kind of product meanwhile: the owner acts on the reason, not the count.

## Seasonal plans (the client's own peak seasons)
- Before a plan says "demand rises before the season", check the books hold that season. A client new to the ERP
  has none: say so, offer a few rises (none, a fifth, two fifths) for the owner to pick, and make "ask your biggest
  customers what they will need" the first date. Their contracts know more than a guess.
- Read who buys before saying who stocks up. A customer whose usual gap between orders is a few days (caterers,
  hospitals) holds no stock, so the supplier carries the season. Traders who order every few weeks may stock up early.
  Show each customer type's share of sales and its usual gap.
- Derive deadlines from the books, not a fixed lead:
  - order the raw material by: the build start less the slowest delivery seen in the last year;
  - ask customers a week before that;
  - agree bought-in goods about four weeks ahead.
  Keep a default only for books with no deliveries, and use the same default everywhere the date shows.
- Capacity is the busiest week seen, not a nameplate: make ahead what the season's weeks need above it. If the
  spare weeks left cannot make it, say how many extra working days it takes.
- Local law and holidays move a plan; look up the client's country. Example, a client in Saudi Arabia:
  - in Ramadan, Muslim staff work 6 hours a day (Labour Law, Article 98), so show normal and 6-hour cases;
  - the private-sector Eid al-Fitr holiday is 4 days from the end of work on 29 Ramadan;
  - Chinese New Year closes factories for weeks: 6 Feb 2027 and 26 Jan 2028 fall just before Ramadan, so goods
    made in China must be ordered well before.
- Raw material on order: count lines with nothing received as coming, and show what is left on part-received lines
  apart ("check it is still coming"); those leftovers are often never delivered.
