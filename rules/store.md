# Store rules

These apply to an online store, a catalogue people can buy from; `pack:screens` applies too.

## Catalogue and product page
- Products, variants, prices, stock and images live in the database and are edited in the admin, never in templates.
- Money is whole minor units (cents) or a decimal type with its currency, never a float.
- Each variant (a size, a colour) has its own SKU, price and stock count.
- A product page shows the name, price, variants, stock, images and description. Picking a variant updates the price,
  the stock and the image; a variant that is sold out says so and cannot be added.
- Listing pages filter, sort and page on the server; a filter with no results says so and offers to clear it.
- Product images come in several sizes with one aspect ratio across a listing, and alt text naming product and variant.
- Each product page carries `Product` structured data with an `Offer` (price, currency, availability) matching the page.

## Stock
- Stock cannot go below zero. Taking it is one statement or transaction that checks and subtracts together
  (`... SET stock = stock - n WHERE id = ? AND stock >= n`), never a read followed by a write.
- The notes file says when stock is taken (at payment, or held at checkout with an expiry); a held item goes back
  when the hold lapses or the payment fails.

## Cart and checkout
- The cart survives a reload and a sign-in, and shows each line, its price and the total before shipping and tax.
- The server prices the cart again from the database at checkout; a price or total sent by the browser is ignored.
- Payment goes through a payment provider's hosted page or hosted fields. Card numbers, expiry dates and security
  codes never reach the server, its logs or its database.
- The build and every test use the provider's test mode and test keys only. No live key appears in the repository,
  `.env.example`, tests or logs, and the app refuses to start in development with one.
- An order is marked paid only from the provider's webhook, its signature checked, or from a server-side query to
  the provider; never because the browser reached a success page. The same event twice changes nothing.
- Taxes and shipping come from settings the owner edits (rates, zones, a free-shipping threshold), never from
  constants. The build does not decide what rates the law sets.
- Each order line keeps the name, price and tax at the time of sale; a later price change does not alter it.
- Returns, shipping and terms pages carry text the owner supplied or approved.

## After the sale
- The buyer sees a confirmation page with the order number and gets one confirmation email; a repeated webhook sends
  no second one. In development emails go to a local catcher, never to real addresses.
- Order states are a fixed set (pending, paid, shipped, cancelled, refunded) with the allowed moves between them;
  any other move is refused.
- A refund goes through the provider, is recorded on the order with who and when, and can put the stock back.
- Marking an order shipped emails the buyer, with tracking when there is any.

## Admin
- Only signed-in staff reach the admin; every admin route checks it on the server.
- Orders: search, filter by state, open one to see its lines, payment, address and history, and move it on.
- Products: add, edit, hide, set variants, prices, stock and images; each stock change records who, when and why.
- A buyer sees only their own orders; another buyer's order number returns not found.

## Before it counts as done
- The screen rules' done-check passes on the catalogue, a product page, the cart, checkout and the confirmation.
- An end-to-end test in test mode adds a variant to the cart, pays with the provider's test card, receives the
  webhook (forwarded by the provider's own tool or a correctly signed test event), and sees the order paid, stock
  down by one and one email in the catcher.
- A declined test card leaves no paid order, takes no stock and tells the buyer why in plain words.
- Two buyers check out the last item at once: exactly one order is paid, the other is told it sold out, and stock
  ends at zero, not below.
- A webhook with a bad signature is refused; the same good event sent twice gives one change and one email.
- A checkout request with a price edited in the browser is charged the database price.
- A refund in test mode shows on the order and, when chosen, restores the stock.
- A search of the repository and the test logs finds no live key and no card number.
