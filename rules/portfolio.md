# Portfolio rules

These apply to a portfolio for a person or a studio, work shown to be hired; `pack:screens` applies too.

## The work first
- The home page's first screen at 390px shows work: at least one project image is in view without scrolling.
- Each project is a card with its image, title and one line (what, for whom, the year); the whole card opens it.
- The owner sets the order of projects in the content, not the date alone.
- Past about twelve projects, a filter by kind of work appears, made of links so it works without script.
- A project the owner marks private stays off every page, the sitemap and any feed.

## Case studies
- A project page says, in this order: what it was and for whom, the owner's role, what was done, and what came of it
  where that can be said; the year and the kind of work are there too.
- Images carry the story; each has a caption or alt text saying what it shows.
- Credits name every collaborator and photographer on that project, linked where they have a page.
- A client's name, logo or results appear only where the content says the owner may show them.
- Each project page links to the next and previous project and back to all work.

## Images and video
- Originals are kept outside the served folder; the site serves sizes made from them (`srcset`, `sizes`) in AVIF
  or WebP with a JPEG fallback, exported in sRGB.
- No served image is wider than 2400px or heavier than about 400 KB unless the plan says otherwise.
- Images keep their own proportions; a crop (`object-fit: cover`) is used only on cards, and the project page shows
  the whole image.
- Video has a poster image and `playsinline`. It plays on a tap, or plays by itself only muted and short, and not at
  all under reduced motion.
- A large view opens on a tap, closes on Escape, on its close button and on a swipe down, and moves through the
  project's images with arrow keys and swipes.

## About and contact
- An about page: who it is, what they do, where they work from, a portrait or studio photo, and clients or awards
  only as the owner supplied them.
- A way to get in touch is on every page: an email link at least, and a form only if it really sends.
- Social and profile links are full `https` addresses of the owner's own profiles, taken from one place.
- The availability line (open for work, booked until a date) comes from one setting, or is left out.

## Fast on a phone
- The home page's first load stays under 1.5 MB at 390px; only the images in view load at first.
- Each page has its own title, description and social card, using the project's own image.

## Before it counts as done
- The screen rules' done-check passes on the home page, the work list, two project pages and the about page.
- A script lists every served image with its width and weight, and none is over the limits.
- A project marked private appears on no page and not in the sitemap.
- Every project page shows credits, a role and the year read from the content, not typed into a template.
- The contact link opens mail with the right address; a form, if there is one, is sent in development and the
  message is seen where the owner reads it.
- A screenshot of the home page at 390px, looked at by a person, shows a project image in the first screen.
