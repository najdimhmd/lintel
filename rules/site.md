# Site rules

These apply to an information or marketing site, pages to read rather than an app to use; `pack:screens` applies too.

## Pages and navigation
- The plan lists the pages; each has one job, said in its h1 and its first lines.
- Every page is reachable from the home page in two steps or fewer; the menu marks the current page with
  `aria-current="page"`.
- On a phone the menu is a button that opens a list: it works from the keyboard, closes on Escape and on a choice.
- The footer repeats the main links, the contact details and the legal pages.
- Addresses are lowercase words joined by hyphens, with no file endings or ids; a changed address redirects (301)
  from the old one.
- Text the owner will change (pages, news, team, prices, opening hours) lives in content files or an editor, never
  inside templates.

## Search engines and sharing
- Every page has its own `<title>` (subject first, site name last) and its own meta description, written for that
  page; a test fails on a missing or repeated one.
- One h1 per page and headings in order, no level skipped.
- Every page has `<link rel="canonical">` with its full address.
- `/sitemap.xml` lists every public page by full address, and `/robots.txt` points to it. A page kept out of search
  is kept out of both.
- A site in more than one language links each page to its other versions (`hreflang`), and the language switch keeps
  the reader on the same page.
- Every page has social card tags: `og:title`, `og:description`, `og:url` and `og:image` (about 1200 by 630).
- Structured data in JSON-LD where it fits: the organisation or local business (name, logo, address, phone, matching
  the contact page), articles, breadcrumbs, events. It states only what the page shows.
- A preview or staging copy is `noindex`; the live site is not.

## Forms and contact
- A form really sends: the message reaches the owner (by email or stored where the owner reads it), and the reader
  sees a success line only after it did. A failed send says so and keeps what was typed.
- A form that is not wired yet is replaced by an email link, or says plainly that it does not send. A form that only
  pretends is never shipped.
- The server checks every field and limits its size; spam is held back by a hidden field, a time check or a rate
  limit before any puzzle for people.
- Contact details come from one place: email as `mailto:`, phone as `tel:` in international form, the address with a
  map link, hours if there are any.

## Errors and edges
- An unknown address returns a real 404 status with the site's own page: what happened, the menu, a way home.
- A server error shows a plain page of the site's own, never a stack trace.
- Legal pages (privacy, terms, imprint) carry text the owner supplied or approved; the build never writes text that
  claims the site meets a law.
- Pages carry an icon for the browser tab and the phone home screen.

## Speed and analytics
- The home page's first load stays under 1 MB at 390px unless the plan sets another budget; a script measures it.
- Maps and video embeds load on a tap, behind a still image.
- No analytics unless the plan asks for them. Where the law where the site runs requires consent, nothing that tracks
  loads before the reader agrees; the choice is remembered, can be changed from the footer, and saying no keeps every
  page working.

## Before it counts as done
- The screen rules' done-check passes on every page.
- A crawl from the home page reaches every page in the sitemap, finds no broken internal link, and sees on each page a
  title, a description, a canonical address and one h1, none repeated.
- `/sitemap.xml` and `/robots.txt` are fetched and checked; a made-up address returns 404 with the site's page.
- The staging copy answers with `noindex` and the live settings do not.
- Each form is sent in development and the message is seen where the owner will read it; a failed send is forced
  once and shows its message.
- The social card tags of the home page and one inner page are read and point at images that load.
- Structured data parses as JSON, and its name, address and phone match the contact page.
- The home page's weight is measured at 390px and is within budget.
