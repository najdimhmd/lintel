# Screen rules

These apply to any project with screens: a site, a store, a portfolio, an app or a game.

## The look and the content
- The client's or brand's own site, logo, colours and type come first: use the real files, not lookalikes. A missing
  logo file is asked for; the build never draws a stand-in for a real mark.
- Everything else follows the design direction in the plan's `design`, its specs or the owner's rules.
- With none given, the first milestone that draws a screen chooses one direction that fits the subject and the people
  it is for, and writes in the notes file what it draws on (a trade, a place, a period, an audience) and why. A
  template look (a centred slogan over a gradient, three icon cards) is not a direction.
- Colours (each theme), type (families, sizes, weights, line heights), spacing, radius and shadows are tokens in one
  file, which the notes file names with the fonts.
- Every later screen keeps to the tokens: a search finds no colour value, font family or radius outside the tokens
  file, beyond a short written list of exceptions. No screen restyles a shared component for itself.
- No lorem ipsum, "John Doe" or grey boxes: text is written for the subject, and text the owner must still supply is
  a plain draft listed in the notes file.
- Images are the owner's, made for the project, or licensed and listed with their source; none is hotlinked.

## Phone first
- Build at 390px first, then check 344px and 430px, then 690px, then a laptop at 1280px and wider.
- The viewport is `width=device-width, initial-scale=1`; zoom is never turned off.
- No sideways scroll at any width. Grid columns that hold content are `minmax(0, 1fr)`, never a bare `1fr`.
- Tap targets are 40px or more with space between them; nothing depends on hover.
- Text fields are set at 16px or more, or iPhones zoom the page when one is focused.
- Long words and figures wrap inside their box; an edge-to-edge page keeps content inside `env(safe-area-inset-*)`.

## The layout check
- `ui-audit/` holds `audit.html` and `audit.py` as the harness ships them (in a project with the UI kit they are in
  `ui-kit/`; read `ui-kit/` for `ui-audit/` below). In development only, the app serves `audit.html` at
  `/_audit.html` and allows framing there; production has neither.
- `python3 ui-audit/audit.py <base url> <page paths>` runs on every page in every language, with `--font <family>`
  when a web font is used, and must exit 0. Fix the page, never the check.
- It fails on sideways scroll, things off screen, clipped text, tap targets under 40px, a web font that did not load
  and a page without exactly one h1. `data-audit-skip` marks only decoration cut off on purpose.

## Accessibility
- Text contrast is at least 4.5:1, and 3:1 for large text, control edges and the focus ring, in each theme.
- Every meaningful image has alt text saying what it shows; a decorative one has `alt=""`.
- Every field has a visible label tied to it; a placeholder is not a label. Errors are words beside the field.
- Buttons are `<button>` and links are `<a href>`; nothing clickable is a bare `div`.
- Everything works from the keyboard in screen order, with focus always visible (`:focus-visible`). Escape closes a
  dialog and focus returns to what opened it.
- `lang` on `<html>`, landmarks (`header`, `nav`, `main`, `footer`), headings in order, a skip link to `main`.
- `prefers-reduced-motion: reduce` stops parallax, autoplay and large movement. Nothing flashes more than three times
  a second. Colour is never the only signal: a state also has a word, an icon or a shape.

## Performance
- Images have `width` and `height` (or `aspect-ratio`) and late content has its space held, so nothing shifts.
- Images are served near the size shown (`srcset`, `sizes`), never more than twice it, in AVIF or WebP. The first
  screen's main image loads at once; everything below it is `loading="lazy"`.
- Fonts are self-hosted `woff2`, two families at most, `font-display: swap`, the first screen's one preloaded.
- Scripts are `defer` or modules; no third-party script unless the plan names it.

## Right to left (when the project has a right-to-left language)
- Those pages carry `dir="rtl"` and their `lang`. One stylesheet serves both directions with logical properties
  only (`margin-inline-start`, `inset-inline-end`, `text-align: start`): no `left` or `right` in layout rules.
- Arrows, chevrons and back icons flip; progress bars and sliders run from the start side.
- Names, codes and figures of the other direction inside a sentence sit in `<bdi>`, a signed or percent figure in
  `<bdi dir="ltr">`. Text people type is taken and shown with `dir="auto"`.
- The font covers the script, and joined scripts such as Arabic get no letter-spacing.

## Before a screen counts as done
- `python3 ui-audit/audit.py <base url> <every page, every language> --font <family>` exits 0.
- A search finds no colour, font family or radius outside the tokens file and its exceptions, and no `lorem ipsum`.
- A test or script checks the tokens' text and background pairs against the contrast above, in each theme.
- Tab reaches every control in order with a visible focus; each dialog closes on Escape and gives focus back.
- With reduced motion on, nothing large moves; each screen is tried with a long name, an empty list and a full one.
- A person looks at screenshots at 390px and 1280px in each theme and language: the audit says the layout holds,
  not that it looks right. The summary names the screens a person should look at.
