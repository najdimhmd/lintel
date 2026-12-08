# API rules

These apply to an HTTP API or a backend service that other programs call.

## Contract and versions
- An OpenAPI (or similar) description is in the repository and matches the code: a test fails when a route, a field
  or a status code is in one and not the other.
- The version sits in the path (`/v1/`) or in a header, chosen once. A change that breaks a caller (a field removed
  or renamed, a new required field, a changed meaning) needs a new version; an added optional field does not.
- A route being retired keeps working until a date written in the description, and its responses say it is retiring.
- Times are ISO 8601 with their offset, in UTC; money is a string or whole minor units with its currency.

## Input and errors
- Every body, path value and query value is checked against a schema at the edge: type, range, length, format.
  Unknown fields are refused or ignored by one rule, written in the description.
- Request bodies have a size limit.
- Every error has one shape, for example `{"error": {"code", "message", "fields"}}` or problem details
  (`application/problem+json`), with a stable code a program can match.
- Status codes mean one thing each: 400 or 422 for bad input (pick one), 401 no or bad credentials, 403 not allowed,
  404 not found, 409 conflict, 429 too many requests, 5xx only for the service's own faults.
- No error carries a stack trace, a query or a secret; every error carries the request id.

## Auth and limits
- Every route needs auth unless it is on one written list of public routes.
- Each record is checked against the caller on every read and write; a record the caller may not see is 404.
- API keys are stored hashed, shown once, can be revoked, and are compared in constant time.
- Rate limits per key and per address come from settings; going over returns 429 with `Retry-After`.
- CORS names the origins it allows; `*` is never used with credentials.

## Writes and lists
- A POST that creates or charges takes an `Idempotency-Key` header: the same key with the same body returns the first
  result; with a different body it is refused. Keys are kept for a time the description states.
- PUT and DELETE give the same result when repeated.
- Lists are paged by cursor, with a default and a maximum page size and a stable order that breaks ties on the id;
  the response carries the next cursor.

## Outbound calls and the database
- Every outbound call has a connect and a read timeout. Only calls safe to repeat are retried, with backoff and a cap.
- Database queries have a statement timeout; a slow dependency fails its request, not the whole service.
- Migrations are versioned files applied by one tool at start or deploy, forward only in production. A breaking
  change is split: add the new, move the callers, remove the old in a later release.
- On shutdown the service stops taking requests and finishes those already in flight.

## Logs and health
- One structured log line per request: time, request id, method, route, status, duration, caller.
- Logs never hold passwords, tokens, keys, card numbers or request bodies with personal data.
- `GET /healthz` answers fast, without auth, and checks only the process; `GET /readyz` also checks the database and
  the dependencies the service cannot work without. Neither shows secrets or internal addresses.

## Before it counts as done
- Every endpoint has tests for success, bad input, no credentials, another caller's record and not found.
- A test walks every route and finds each one either needs auth or is on the public list.
- The description-matches-code test passes, and the description passes an OpenAPI validator.
- A POST repeated with one idempotency key creates one record; the same key with another body is refused.
- A list test pages through more records than one page holds and sees each exactly once.
- Going over the rate limit in a test returns 429 with `Retry-After`.
- An outbound call to a server that never answers fails within its timeout in a test.
- Migrations run from an empty database and from the previous release's schema.
- Both health routes answer, and `/readyz` fails while the database is stopped.
- A search of the test run's logs finds no token, password or key.
