# Rules for data from outside the client

These apply when the app fetches prices, news or other figures from the web.

## Outside data
- A feed is fetched with the HTTP client the app already has. Never hang a feed on an optional package that the image
  does not install: such a feed exists in the code and never runs anywhere.
- Each feed is tested against a reply recorded from the real service (kept in `tests/fixtures/`, with the date it was
  recorded), plus broken replies: an error status, an empty body, a block page, rows with bad values. Tests that only
  run with the network off prove the failure path and nothing else.
- Before a feed counts as done it is fetched once for real from the server it will run on, and the result is reported.
- Feeds run on their own schedule, apart from the main sync, so one failing does not starve the other. A request is
  retried once; after that the last good reading is kept and marked as old.
- On sample data the scheduler runs only the jobs that need no client system. A sync that can only fail writes a
  failure the owner then sees.
- When the owner wants "everything" watched, check every candidate source for real, from the server it will run
  on, and record per source: answers a plain request, what its rules file and terms say, and the verdict. Use what
  answers and is not forbidden; leave out anything behind a login, a bot check or terms that forbid automated use, and
  say so with the legitimate alternative. Never build a way around a block.
- Whole-web coverage (news the feeds miss, Arabic, rules, posts search engines index) comes from the model provider's
  own web search tool run by the scheduled job, with a cap on searches and spend, not from scraping search engines.
- Social posts nobody may collect automatically are brought in by people: a "send to the app" path where the owner
  or staff share a link or screenshot and the assistant files it with its source and sender.
- A figure whose provider allows internal use only is not shown to the client until the provider agrees in writing.
- Run every reader once from the production server before calling it done. A data-centre address meets anti-robot checks
  a laptop never sees; list those sources as blocked and cover them another way, never by disguising the requests.
- A TLS failure is not always a block: a site may send its certificate without the issuing certificate. Ship that public
  issuing certificate with the app (checked against the trusted roots); never turn verification off.
- Test with one shared stub that answers every outside address from recorded replies and fails any address it does not
  know, so no test can reach the network by accident.
- A value read out of free text (a pack size from a product name, a date from a link) carries a "needs a check" flag when
  the reading is unsure, and an outlier against its peers is held back. Show the flag; never guess.
