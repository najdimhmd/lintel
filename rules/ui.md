# UI rules

These apply to every screen a build produces. A good screen takes one thing from each of three sources:

- **Organisation** from a well-ordered admin tool: a grouped menu, one page title, a toolbar, clean tables with tags
  and a row action, numbered pages, records and forms in modals.
- **Finish** from a polished phone app: a glass shell, a blurred scrim, a modal with an eyebrow, a title and a round
  close, pill choices, a glowing primary button.
- **Look** from the client's own brand: their logo, their colours, two or three widgets drawn from their trade.

The kit in `ui-kit/` (`kit.html`, `kit.css`, `kit.js`, `assistant.js`, `audit.html`, `audit.py`) is all three already put
together, with the tool that checks the result. Build from it.

## Before starting
- When the owner names a reference ("like the demo", "like that tool"), find that exact thing and look at it running
  before building. If it cannot be found, say so at once; never build from a guess at what was meant.
- Name features in the client's own brand where the owner does (an assistant called "<Client> AI", not "Assistant").

## Brand first
- Start at the client's own website: it has the real logo file, the exact brand colour, their typefaces and photos of
  their own work. Use those, not lookalikes.
- Before choosing any colour, find the client's logo and brand: their website project, product photos, packaging,
  letterhead, anything on disk or supplied. If there is no logo file, lift the wordmark from a photo of the product or ask
  for it; never ship a letter in a square in its place.
- Set `--brand`, `--tint`, `--hero`, `--hero-ink` and `--logo` at the top of `kit.css` from that brand, in light and dark.
- Draw two or three small details from the client's trade (a shape from their product on the figure cards, a gauge
  that looks like what they make or ship). The rest stays plain and readable. The kit ships without any.
- Read the reports the owner already gets each day (exports, stock sheets, spreadsheets) and give each one a page that
  says the same thing better. A report they read daily with no page for it is a missing feature.

## Type
- Latin: one plain, sturdy, self-hosted typeface, first in the font stack: the client's own if their site has one,
  otherwise IBM Plex Sans. Confirm in the browser that the face actually loaded.
- Arabic: plain and basic above all. Owners found both IBM Plex Sans Arabic and the Apple system Arabic hard to read
  ("not readable, keep it basic"). Before choosing an Arabic face, put the candidates side by side with real text from
  the app (a title, a muted line under it, a large figure with its unit) and let the owner pick; then self-host the one
  chosen so every phone shows the same. Set the whole Arabic page in it so digits match the letters. Noto Sans Arabic
  is the default an owner picked over Plex Arabic, the phone's own, Noto Naskh, Tajawal and Cairo; the kit ships it.
- Muted lines in Arabic need more contrast and size than in Latin: no grey lighter than the muted token, and nothing
  under 0.85rem.
- Arabic is set one size larger than Latin (17px against 16px) with line-height 1.75 and no letter-spacing. Regular and
  medium weights only for running text; nothing lighter than 400.
- Text over a photo sits on a dark cover of at least 90% on a phone.

## Right to left
- Use logical properties only (inline-start/end, margin-inline, text-align start/end), so one stylesheet serves both
  directions. Chevrons and arrows flip; charts and progress run from the start side.
- Names, codes and figures inside Arabic text are wrapped so they keep their own order (`<bdi>`, and `dir="ltr"` for a
  signed or percent figure). Western digits in every language.
- Never join text of two directions in one run ("English name · 4 كلمة"): each part gets its own `<bdi>`, or the line
  shows one language only. The algorithm reorders a mixed run into nonsense.
- Pills and badges count as Arabic text: a figure inside one is wrapped like any other ("عرض بخصم 43%" shows as "%43"
  otherwise), and a signed change is wrapped whole, sign included (`<bdi dir="ltr">+5.0%</bdi>`).
- Arabic nouns change form with the number, so a template never puts a count before a noun ("{n} علامة"); write the noun
  first and the count after a colon ("العلامات: {n}"), or a phrase that does not agree with it ("{n} خلال 30 يومًا").
- A CSV download starts with a UTF-8 byte-order mark so Excel reads Arabic; an Excel sheet is marked right-to-left.

## Phone first
- The owner uses a phone, often a fold. Design and check at 344px (fold cover), 390px, 430px and 690px (fold open)
  before anything wider. A laptop is the last width to check, not the first.
- No sideways scroll at any of those widths, tap targets of 40px or more, the menu in a floating dock at the bottom.
  The page's primary action sits in the headline block or the toolbar, where it covers nothing.
- Grid columns that hold content are `minmax(0, 1fr)`, never bare `1fr`: a bare one grows with its content and
  pushes the page sideways.
- On a phone a table row is a card (name, the key figure, the status) and a modal is a bottom sheet.

## The home is this week's actions
- An owner opens the app to be told what to do, not to read figures. The home is "this week": at most five actions,
  ranked by what has a date first and then by the money each moves, every one with its amount, one line of why, and one
  way to act (call, a drafted message, the list it means). The four numbers they check sit on the headline above it;
  under it a short list of the other places. The full dashboard moves under More; nothing is deleted.
- The menu is four everyday places (this week, money, stock, ask the assistant) and More; the dock lights More when a
  page under it is open, and the More page says in one line what each page is for.
- A figure the ERP's data bends (unmatched payments, products with no cost, customers with no type) says so next to it,
  and one page lists for the client's accountant what to fix, why it matters and where in the ERP, with the records and
  a spreadsheet download. Order that list by how much it bends, not by amounts that mean different things.
- A phone number from the ERP becomes a call and a WhatsApp link on the owner's device only; it never reaches the model.
- The week's list is a to-do list, not a report: every action opens a sheet with the work (the people or items, each
  with its own buttons) and three ways to close it: done, snooze a week, not for me. Done ones wait below with an
  undo; the next action moves up. A snooze holds across the turn of the week.
- Count what the app brings in: note each call, message and promise, and say at the top of the week what was done
  this month and what customers who were chased then paid. A promise to pay (amount, date) is checked against the
  ERP's payments as open, kept or broken.
- Keep one new way to earn (a price to check, an offer to make) among the five, so the list is not only chasing.
- On a phone a data table shows its first column and two figures; a table whose point is in a text column (the
  product of a price, the goods to offer) names that column to keep.
- The assistant opens with up to three questions taken from this week's open actions; today's figures and the other
  suggestions wait behind a tap.
- On a phone, a row's buttons take the full width under its text and wrap; a dock label is the short form of the
  page name (a long one is cut off).
- A list of dates puts each date on its own line under the title, with how long is left beside it and why under it. A
  date in the row's right-hand value column squeezes the text to a strip on a phone.
- A signed percent (+20%) inside right-to-left text sits in `<bdi dir="ltr">`, or Arabic shows "20%+". A choice
  between a few scenarios is a segmented row of links (`?rise=20`, `aria-current`), so it works without script.

## Foldables and installing as an app
- A client on a book-style foldable (Galaxy Z Fold) uses two screens:
  - **Folded:** the cover is a phone, about 344 to 480 CSS px wide. Keep the phone layout and check it at 344.
  - **Opened:** the inner screen falls between phone and laptop, about 700 to 1023 px wide, and on the Fold8 it is
    wider than tall. Pages that are stacks of cards there:
    - sit in two CSS columns (`columns:2`), with the hero, tables and splits spanning both;
    - keep the column gap centred, so the crease falls in it, and widen it to the real fold under
      `(horizontal-viewport-segments:2)` with `env(viewport-segment-left 1 0)`;
    - cap the dock at a thumb's width (about 580 px), and shorten the hero when the screen is short.
  - Columns put margins on children: exclude `dialog`, or open modals lose their centring.
- Do not trust published specs for CSS sizes: pixel ratio and display zoom change them. Have the page report each
  new viewport size once a visit (width, height, pixel ratio, fold segments, installed or not) to a validated
  endpoint. Keep one row per person and size with a count, and read it before tuning further.
- Check layouts with headless Chrome through a same-origin page that frames the app at the exact size. Headless
  Chrome will not make a window narrower than about 500 px. The framing page can preset localStorage to skip
  first-visit screens.
- Before naming a new layout class, search the stylesheet for it: reusing `.duo` broke the laptop layout.
- "An app for his phone" means making the site installable, not building an APK:
  - a web manifest (name, start_url and scope `/`, standalone, the right `dir` and `lang`, icons plus maskable
    ones with the mark inside the middle 80%) and a service worker that answers only offline navigations and caches
    nothing, so no figures stay on the device;
  - behind Cloudflare Access, link the manifest with `crossorigin="use-credentials"`, and add `manifest-src 'self'`
    and `worker-src 'self'` to the CSP;
  - offer an install button only after `beforeinstallprompt` fires.

  An APK means sideloading warnings or a Play listing, plus a public `assetlinks.json` hole in Access.

## Phone notifications (Web Push)
- An installed site can notify like an app: one module sends a push, one decides what is worth sending.
- **Sending:** use the project's own `cryptography`, `pyjwt` and `httpx`, not a new library in a hash-pinned
  lock. Encrypt with aes128gcm (RFC 8291) and pin the code with a test against the RFC's appendix example. Sign
  with VAPID (RFC 8292). Keep the private key only in the server's `.env`: generate it there with openssl and append
  it unseen.
- **Posting:** post only to the browsers' push services (an allowlist of hosts, https, port 443, no userinfo).
  A subscription endpoint is user input, so anything else would let the server be steered at arbitrary addresses.
- **Ownership:** a phone belongs to whoever turned it on. Subscribing an endpoint registered to someone else gets
  a 409. People taken off the sign-in list (an empty list means no one) lose their phones and are sent nothing.
- **Delivery:**
  - Claim each notice per phone, with a lease that lapses and a token; only the claiming run settles it, as sent
    or given back. A crash or one failed phone then never loses a notice and rarely repeats one.
  - Give each notice its own tag, so a repeat replaces it on the phone.
- **Content:** ask the owner what may show on a lock screen. The default is amounts, no customer, brand or company
  names.
- **Timing:** send only in the daytime, and set the TTL to the evening, taken at each send, so a phone that
  reconnects at night stays quiet.
- **Phone side:**
  - Ask for permission inside the tap, before any await.
  - Re-register the browser's subscription with the server on each visit, and turn the switch off when the
    server refuses it.
  - Show the switch only where `PushManager` exists. On iPhone that means only once installed.

## Fewer, larger blocks
- A page is a handful of big blocks, not a wall of small widgets. The owner's words after a version with a strip of four
  small figures and a row of four small tiles: "many stuff are put together in small widgets".
- Key figures: at most four per page, as large cards laid across the foot of the page's headline (one label, one big
  number, one line under it). Two by two on a phone, four across once the headline is 780px wide (a container query on
  the hero, not a viewport query, so the laptop sidebar and the opened fold both count right). Never a second row of tiles.
- Secondary figures are lines in one list card ("Also worth knowing"), each opening its modal.
- A card's header holds its title, one line under it and at most a short link. A summary pill there squeezes the title
  into a thin column on a phone; put it beside the table's count in the toolbar.
- A modal's body is plain labelled rows with the first one larger, never a grid of small boxes.
- Long text opens with its first two paragraphs on a phone and a "read all" link.
- Light is the default theme. Dark is a per-device choice from the switch, remembered in a cookie.

## Organisation
- Menu: every page in small titled groups in the sidebar. The phone dock holds five at most: the everyday places and
  More, which lists the rest; a page under More lights More in the dock.
- One h1 per page, in the hero. The page's key figures inside the hero, across its foot. Then cards.
- Every widget has a title: a card has a header, a figure has a label a stranger would understand, and the figures
  as a group carry an aria-label. Nothing floats untitled.
- A list of more than six is a data table: search, one segmented filter, the count and the primary action in its toolbar;
  numbers right-aligned; status as pills; a row action; numbered pages under it. Up to six, rows in a card.
- Never squeeze a table into a narrow card, and never wrap a record's details into a cell. The row shows three or four
  things; the rest is in its modal.
- Plain words, written from the reader's side. Western digits in every language, Arabic included.
- Time as the owner counts it: days under six weeks, whole months after ("about 4 months of their sales", never "126
  days"). What is owed is shown by the month it was billed, the way the accountant ages it.
- The accountant's own report (an ageing) keeps his columns and grouping even when wide: the table scrolls inside its
  card with the name column frozen, a subtotal row per group and a total in the foot, a month-end picker, Excel and a
  landscape print. Zeros are a faint 0, credits in the good colour. A group row spanning the table sets text-align:start
  itself, or a last-child alignment rule pushes its only cell to the far end.


## Modals
- Use them freely, centred on a laptop and as bottom sheets on a phone: a figure opens its breakdown, a row opens its
  record, the primary action opens its form. Not a side drawer, and not a second page.
- Head: where it belongs (eyebrow), what it is (title), a round close, on the brand band. Body: labelled figures in a
  two-column grid, or the form. Foot: one primary button, a destructive one only with a second confirming tap.
- Forms live in a modal: pill choices for a small set of options, labelled fields with a hint under each, one full-width
  primary button. A list typed by hand (other spellings, brands) is a textarea, one per line, with `dir="auto"`.
- A sentence (who added it, when) is not a figure: it goes in a muted line under the figures, never in the figures grid
  where it is set large.
- On a phone the column headers are hidden, so a bare number in a row card carries its unit ("7 in 30 days").
- One row, one short value. A value that needs a sentence ("up 3.1% from 41.50 on 4 September") squeezes its label into
  a thin column on a phone; split it into rows (now, before with its date under it, the change as a pill).
- The first row is the figure that matters most, set large; never a pill or a sentence there.
- A dialog's `close` event comes later, not at the moment it closes; Chromium sends it with the next frame it draws.
  What must follow at once when the page closes it (the keyboard going back to what opened it) is done there and
  then; `close` is kept for Escape, and one that arrives after the dialog was opened again is ignored. A test that
  waits on a made-up clock for `close` can fail on a machine that draws late.

## AI workspace
- When an app gets an assistant, build it to this pattern (the page script ships as `ui-kit/assistant.js`): a chats
  store, a module of named report tables the tools read, and a dependency-free Excel writer on the server; per-person chat
  history with rename, delete and search; four to six suggested questions and two
  follow-ups; "checking..." lines while it works and a stop button; answers made of short text plus tables and bar or
  line charts; every table and chart downloadable as CSV and Excel; a daily cap shown as "N left today".
- The chat owns the screen. The workspace fills the window with no page scroll: a narrow history column (about 250px,
  no header of its own, search and "new" on one row), a slim chat header holding the title and the questions-left count,
  the thread scrolling inside its card, and the question box fixed at its foot. On a phone it fills the space between
  the top bar and the dock, history opens in a modal, and four suggestions fit without scrolling. The owner's words on a
  roomier first version: "there is many empty spaces ... give more and bigger space for the chat itself".
- The model never types a figure into a table or chart. Tools return rows the server keeps; show_table and show_chart
  point at those rows; ranking is a tool. Any figure in its text that is not in what it read is flagged to the reader.
- Tools read; the only writes are proposals. A change inside the app (a saved setting, a name on a list the owner
  keeps, putting an alert away) is a card the reader confirms: it runs once, for that reader, records who and when, and a
  second tap does nothing. Nothing is written to the source system (the ERP) and nothing is sent: messages are drafted
  for the reader to edit, copy or open in WhatsApp, and the card says so.
- Private names go to the model as codes and are turned back for the reader. Every tool result passes through the
  name-to-code replacement before it is sent, not only the tables: a new tool is where a name leaks.
- The assistant is the place to start. Its first screen is today's picture, a tile per thing worth a look (cash and its
  lowest point ahead, money past due, who to call, what customers dropped, stock running out, the month against last
  year, the next deadline), each tile asking its question. Every record elsewhere carries an "Ask" button that opens the
  assistant with the question asked (`?q=`); a link from another site only fills the box, so it cannot spend questions.
- Beyond tables it answers about one record named in plain words in either language (a customer card, a product card),
  and works decisions out as a card of figures: a verdict, one figure a row, and what the sum leaves out. These, and
  the proposals above, work without the model whenever the words are clear enough; the model adds the advice.
- After an answer, three follow-ups: the card's own first (a reminder for a customer past due), then the suggestions.
- A deep link (`?q=`) asks on arrival only when the server saw `Sec-Fetch-Site: same-origin`; pages that send no
  referrer leave `document.referrer` empty, so a referrer check silently turns every in-app link into "fill the box".
- Voice both ways from the start, on the phone's own speech: a microphone in the question box (hidden where the browser
  cannot listen) asks in the page's language; a question asked by voice is answered aloud, and every answer has Listen.
  The server sends each answer's spoken version (the text, a card's verdict and first figures, a table's first rows,
  currency after the figure, signs as words, no codes). Start speech inside the tap (iPhone allows audio only there),
  read in sentence-sized pieces, and stop speaking when a new question starts. Better voices come from a speech service
  through the server, on the client's own account and with the owner's agreement that questions and answers go there.
- Another client's assistant is a source of lessons, never of code or keys: rebuild, on this client's own accounts.
- The model's text arrives with light markdown (bold, "- " lists): render those, built as text nodes so nothing in an
  answer becomes markup. The number check counts what the model was told (the system brief) as read.
- Names become codes only by words that identify a partner: never the language's ordinary company words (Arabic names
  are full of them: المنتجات, الصناعية, للتجارة) nor any word of the client's own product and category names. Test a
  question in the client's language against the real partner list before going live; a bent question looks like a
  confident wrong answer.
- The assistant is a gateway-agnostic Claude client: the official SDK with a base URL and bearer token reaches gateways
  that speak the Messages API (OpenRouter); vendor-only request extras are left out there.
- Without an API key the page still answers its suggested questions from the same reports, and says that it is doing so.
- Inline page scripts kept in a server language's strings need their escapes doubled (`\\n`, `\\d`), and a test
  parses every page's script (`node --check`): one bad escape stops the whole script, silently, and the page looks fine
  until something is clicked.
- The web process uses its own spend-capped key (see the going-live rules), and the reader sees how many questions are
  left today.

## Money decisions
- A figure taken from the owner's words (a discount rate in "draft a 2% discount") is used only when he names exactly
  one, plainly. A sign, a fraction, a range or a second rate beside it means the app asks, never guesses.
- The owner's cost of money is one saved setting that every money figure reads (credit cost per customer, cash or credit,
  buy ahead, cash discounts), changed by him from a calculator or a confirmed card, never a constant in code.
- Compare in today's money at that rate, give the price where the choice flips, and check paying now against the cash
  ahead: the bank balance plus open customer invoices on the day each customer usually pays, less open supplier bills
  on their due date. Say what that leaves out (salaries, rent, sales not yet invoiced), and say it when the cash would
  not stretch, in the first line rather than in a row below.
- A cash discount for a slow payer is offered below what waiting costs (a share of it, in half-percent steps), and only
  where it is worth at least one percent; show the cash it brings in sooner and what it saves in a year.
- A "month so far" in the first days of a month says nothing: show the last full month against the same month a year
  before instead.
- Books younger than a year: "last year" labels say "since <first day>", comparisons with a year the books lack are
  left out (never a −100%), per-year figures are scaled from the months there are, and the model is told the start.
- A loss that comes out negative means nothing is missing: say that, with the amount the counts exceed the records,
  never show a negative loss.

## Outside figures
- A figure fetched from outside (a price index, a tariff, a rate) is shown as a figure: the number, its unit, how it
  moved, the date it is for, and one plain line naming the source and what it does and does not say about the owner's
  own costs. A pill saying a feed is "available" is not a feature; the owner asked "where is this?" about exactly that.
- Put it beside the owner's own matching figure (a price index for an input next to what the client pays for it), so the page answers a
  question instead of quoting a market.
- A figure that could not be refreshed shows its last good reading and says how old it is. With no reading at all the
  card says so; the page never breaks and never shows a zero.
- A trend is a line chart scaled between its lowest and highest point (`.chart.free`), with short axis labels and the
  first and last label kept inside the chart. A calculator the owner would otherwise run by hand lives in a modal with
  its inputs pre-filled from what the app already knows.

## Alerts
- Alerts are worked out in code on a schedule from figures the app already holds; each threshold is a named constant.
- An alert fires on a change (a promotion that started, a price that moved, a deadline now close), not on a state that
  was already true, or the first day drowns the owner. Check how many fire on the first real run before shipping.
- Each alert is stored once under a key naming what fired and for which period; it ends when its cause goes and comes
  back if the cause returns. Seen and dismissed are per person.
- Show them as a titled card (the three most important on the home page, all of them on the page they belong to), and
  the unseen count on that page's menu item (`.count` in the kit). Opening that page marks them seen.
- Each alert's modal has the figures, one action that opens the right place already set up (a calculator filled in by
  link, a table searched with `?q=`, a record's own modal on its page with `?open=<modal id>`), and a dismiss button.
- A rule that finds a backlog on its first run (every loss of the past year) alerts only on cases that became true
  recently and are worth money (both named constants); the rest are listed on their page, not raised.

## Lists the owner keeps
- A list that steers the app (what to watch, which brands count as rivals, thresholds a person would tune) is data the
  owner edits on its own page, not a file in the code. The code ships a starting list and copies it in once; a list the
  owner emptied is never refilled.
- Each entry opens its modal: its figures, its latest effect, then the form. "Add" sits in the headline and the toolbar.
- Taking one off keeps it, with who and when, in a "taken off" card with "put back". It needs a second tap on the same
  button, never a browser dialog.
- A change shows at once: apply it to what is already stored when it is saved, and say what it changed ("Saved. 12
  stored stories name it."). Say plainly which effects wait for the next scheduled run.
- Cap the list's length and each entry's parts, and refuse words too short to mean anything; each refusal is a code the
  page puts in words beside the field it is about.

## The page's headline ("stage")
- When the owner asks for "a big change, not a real redesign", change the skeleton every page shares and leave the
  content, pages and features alone. Done once (2026-12-02), the change that read as big: the headline, the figures,
  the action cards, the dock, the cards' finish. Nothing about what a page says moved.
- Every page opens on one stage: the date and how fresh the data is on top, the two-part title (what the page is, then
  what it is for as a smaller second line), the page's own actions as glass pills, the key figures as white sheets
  overlapping its foot. A slogan alone as a headline wastes the first screen; the figures give it a job.
- On a phone and an opened fold the stage runs edge to edge and up under the top bar. The top bar is clear over it,
  with a white logo and glass switches, and turns to glass once the page scrolls: a `scrolled` class on the root from
  a passive scroll listener, applied only on panels the server marked `staged` (the page's first block is the hero).
  Negative margins use the same gutter variables as `main`'s padding, so they cannot drift apart.
- The browser bar and the installed app's status bar take the stage's darkest colour (theme-color and the manifest's
  theme and background colour), so the top of the screen reads as one piece.
- A figure sheet's perforation runs along its bottom edge, the edge over the page; along the top it would show the
  page's colour over the stage.
- The week's actions: an icon tile in the colour of the action's kind (money, goods, customers slipping, the season,
  the books) with the rank on its corner, what and why clamped to two lines, then the amount and a "who / which /
  open" link with a chevron. The card's one button stretches over the whole card (`::after`, inset 0), so a thumb can
  land anywhere. A ring in the list's header shows how many of the week's actions are done.
- The assistant sits in the middle of the dock, its icon raised as a round button in the stage's gradient.
- Line charts fill down to their base in a faint brand wash and mark only the latest point; hover or focus shows the
  others.

## Glass
- Glass (blurred translucent surface with a light rim) on the sidebar, the top bar, the phone dock and modals. Cards are
  solid. A blurred scrim sits behind a modal.

## Leave out
- The signed-in email, demo or environment banners, explanatory subtitles that repeat the title.
- Languages nobody asked for. Offer exactly the ones the owner named.
- A second design system, or a component restyled for one page. If the kit lacks something, add it to the kit.

## Before UI work counts as done
- Run the audit: `python3 ui-kit/audit.py <base url> <every page, in every language> --font <the web font>`. It checks
  sideways scroll, things off screen, clipped text, small tap targets, one h1 and the font, at 344, 390, 430 and 690px,
  and must exit 0. A milestone that changes a screen runs it in its done-check. It once caught a sideways scroll on an
  Arabic page that screenshots had not shown.
- The page tests assert structure, not only content: one h1; every card has a title; every `data-open` names a dialog
  that exists and has a title; every data table has its search box and pager; the dock holds five pages or fewer.
- A page test in a browser waits for the thing it reads, not for the page being drawn: data that comes a moment later
  leaves a loading state on screen, and the test fails on a loaded machine only. Make the data come late once, on
  purpose, and see every such test still pass. A test that needs motion, or its absence, forces it with a browser flag.
- Then a person looks: each page in a real browser at phone width and laptop width, light and dark, each language, with
  at least one modal of each kind opened. Passing tests and a passing audit say the layout holds; they do not say it
  looks good.
- Compare it with `kit.html` side by side.
- A page's own stylesheet never reuses a class name the kit defines, unless it means to adjust that very part. The kit
  styles short names (`.live`, `.chip`, `.tile`, `.say`, `.cols`, `.more`, `.pulse`, `.body`), and a page that picks
  the same word for something else inherits the kit's look with no error anywhere: twice this gave an invisible label
  and a button with a stray border. Keep a test that lists every class in the page's stylesheets, takes away the kit's,
  and fails on any overlap outside a short written list of parts adjusted on purpose.
- Every value a page shows from a file or another program is made one known kind on the server (a number, words, yes
  or no, or nothing) before the page gets it, and a test puts a wrong kind in every place of every file to prove it.
  A page that trusts the shape of what it reads breaks on the first half-written file.
- The audit counts a thing as off screen when the box that cuts it off only hides it (`overflow: hidden`). Only a box
  that scrolls, or a box that shortens its own run of text with an ellipsis or a line clamp, excuses it. A block
  inside such a box is not excused, and neither is anything for being `aria-hidden`: decoration that is cut off on
  purpose is marked `data-audit-skip`. Each of these once let something wider than a phone pass.
- Look at a page after its second and third refresh, not only its first draw. A note drawn once and then removed by
  the code that tidies a neighbouring list was gone eight seconds after every page load, and no test that read the
  first draw could see it.
- Anything a page does a little later (a walk ending, a colour fading, a mood going back) goes through one scheduler
  that can cancel all of it at once. Moving, pausing or closing an animation then leaves nothing behind. A position
  in a replay is rebuilt by applying the same steps that playing applies, at once and without movement, never by a
  second description of the state that can disagree with the first.
- A page that reads files someone else writes opens nothing through a link, reads only plain files and never waits
  on one (a pipe can sit where a file should be), takes a growing file in pieces of a fixed size, and reads again
  what it could not read a moment ago. Test it with a pipe in every place a file goes.
- A test page with nothing moving on it gets few animation frames in a headless browser: drive such a test with
  timers, not frames.
- A milestone that changes a screen sets `preview` and `checkpoint = true` in the plan, so the owner sees screenshots
  before the next milestone starts.
- A page that follows something alive keeps long text off the page: each subject (the plan, the files, the check,
  the review) is one line on a card, and the whole of it opens in a centred dialog. Three panes of text side by
  side were sent back as overwhelming. A card left open is redrawn when what it shows changes.
- A list of past work is a picture to explore, not rows: one mark per unit of work sized by what it cost, a switch
  for the measure, a lane of when it happened, the same unit lit in every picture when pointed at, and a dialog on
  click.
- A class name the script gives a part must not be one the page's frame already uses (`.bar`, `.run`, `.side`,
  `.foot`): a chart's bars once took the top bar's layout. Search the stylesheet for a name before using it.
- A browser without a screen runs timers but may not advance CSS animations or fire `transitionend`: its clock can be
  a made-up one, and the machine may ask for reduced motion. Judge motion in a real browser, and never make a state
  depend on an animation ending.
- A click-through test needs no browser driver: a page of the same site frames the page under test, uses it and
  writes what it saw as JSON, and the test reads that. Serve it through a route that exists only in development.
- Never leave a server the owner is watching half changed: put a new script and its stylesheet in place together.

- A page that shows work in progress is a drawn place, not a dashboard: a room with one piece of furniture per
  kind of work, characters that walk to the thing in use, a line of machines for the steps, and real details on
  the furniture (the command on the terminal's screen, the plan's ticks on the board). A stepper and a bar chart
  with the same data were sent back as "nothing fancy"; the drawn room was accepted at once. The first page is a
  room of the same world, not a table.
- What an agent wrote is shown as it meant it: lists, bold, headings and code are drawn, built from text only.
  Raw `**` and backticks in a dialog were sent back.
- Every figure on a page that follows something alive is checked against what the thing itself wrote, while it
  runs, at each phase: mid-call, between a run ending and its check ending, between passes. Three were wrong on
  the first real build: the spend left out the run still going, the command in flight was unknown until it
  ended, and a builder waiting for its check was drawn as a failed pass. If the page cannot know something, fix
  what the thing writes, not the page's guess.
- A check of every class name against the whole stylesheet is run by script before a name is used; a rename by
  pattern is checked the same way afterwards (`.back`, `.wall`, `.run` each collided once more).
- Both themes are looked at before a scene is called done: a tint mixed for dark turns to mud on white.
- Work long enough to span many builds is shown whole in one picture: how many phases and which one now, milestones
  done out of the total (a guess for parts not planned yet, marked as one), where the work stands, what comes next and
  the next date due. The owner's words before it existed: "I can't tell how many phases or milestones my project has,
  or track it from A to Z". A strip of cells was sent back as "very sharp, not friendly"; draw it as a place (a road
  with signposts, stones, the worker standing where the work is) and fold the full list under it, the part at work
  open inside.
- A drawing sized to its box grows with a short subject: three phases came out three times too large. Spread a short
  subject across a minimum width instead of scaling it up, and let a long one scroll sideways inside its own box,
  opened where the work stands.
- A total with a part of unknown size is a question ("2 / ?", "1 plan not sized yet"), never an exact fraction or a
  full bar.
- The keyboard is kept by a part's name (its file, else its title, with a count added to a repeated one), never by its
  place in a list: one added before it moves an index onto a different part.
- A page that reads many files each time it is asked keeps what it read by fingerprint (device, inode, size, both
  change times) and spends a fixed budget of bytes per look, always reading at least one more, so a later look
  reaches what an earlier one could not and nothing is starved. A list cut short by a cap says so instead of
  looking finished where it was cut.
- A server already running keeps its old code: restart it before judging a picture of a change to the server side.
