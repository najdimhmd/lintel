# App rules

These apply to a consumer or team web app with its own brand that people sign in to; `pack:screens` applies too.

## Sign-up and sign-in
- Passwords are stored only as a slow, salted hash (Argon2, bcrypt or scrypt), never plain or reversible.
- Sign-in gives the same answer for an unknown email and a wrong password, and is rate limited per account and per
  address.
- A password reset is a one-time link that expires within an hour and stops working once used or once a newer one
  is sent.
- Sessions are cookies marked `HttpOnly`, `Secure` and `SameSite`; signing out ends the session on the server too.
- Every form that changes something is protected against cross-site requests (a token, or `SameSite` with an origin
  check).
- After sign-in the person goes back to the page they asked for, only when it is a path of this site.
- Team apps: an invite is for one email and expires; removing a member ends their sessions at once.

## Who sees what
- Every read and write checks on the server that the record belongs to the person or their team.
- Roles are a fixed set checked on the server; hiding a button is not a permission.

## States
- Every screen that shows data has four drawn states: loading, empty, error and full.
- Empty says what will be here and offers the first action, never a blank area.
- Loading shows a shape of what comes after a short wait; a quick answer shows no flash.
- An error says in plain words what went wrong and offers to retry; never a stack trace or a bare code.
- A button that sends is disabled while it waits, so a double tap sends once.
- A change shown before the server confirms it is undone, with a message, when the server refuses it.

## Forms and validation
- The server checks every field; the browser's checks are only for speed.
- An error sits beside its field in words, the form keeps what was typed, and focus moves to the first error.
- Fields use the right type and keyboard (`type="email"`, `type="tel"`, `inputmode`, `autocomplete`).
- A long form keeps a draft, or warns before leaving with unsaved changes.

## Settings and the person's data
- Settings hold the name, the email (changed only once the new address confirms), the password and anything the
  person tunes.
- The person can download everything they put in, in a common format (JSON or CSV), from settings.
- The person can delete their account from settings after confirming; their data is removed or made anonymous, and
  the page says plainly what is kept and why.
- A privacy page says what is collected, why, who else receives it and how to ask about it; the owner approves its
  text. Where the law where the app runs requires consent, no tracking loads before it.
- Keys to other services live on the server; nothing in the browser's code or storage holds one.

## Offline and slow networks
- The notes file says in a sentence or two what the app does offline, and the app does exactly that.
- With no network a line says so; actions that need it are disabled or queued, never shown as done.
- Every request has a timeout; a slow one shows progress and a failed one offers to retry.
- An expired session sends the person to sign in and back to the page they were on, with typed work kept.

## Before it counts as done
- The screen rules' done-check passes on every screen, signed out and signed in.
- Tests cover sign-up, sign-in, a wrong password, the rate limit, a reset link used twice and one expired, and
  sign-out ending the session on the server.
- A test signed in as one account reads, edits and deletes another account's record by id and gets not found each
  time.
- Each data screen is shown loading, empty, error and full, in a test or by forcing each state.
- A test sends the server what the browser would block, and the server refuses it with field errors.
- Export returns the person's data; deleting the account removes it, and signing in afterwards fails.
- With the network turned off in the browser, the app says so and no action claims it succeeded.
