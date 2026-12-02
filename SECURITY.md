# Security

CartGuard is a demo that shops in a bundled test shop. This page says what its code enforces, and what it doesn't.

## What the code enforces

| Risk | Protection | Code |
|---|---|---|
| A page or the model changes your budget, brands or quantity | Changes to these are refused unless they match something you said since the last accepted change. Going back to one item is always allowed | [rules.py](src/cart_guard/rules.py) |
| The model never records your rules, so there is nothing to enforce | Searching and cart checks wait until the product is recorded. If you mentioned an amount of ₹100 or more, a budget must be recorded too, unless you said there isn't one | [rules.py](src/cart_guard/rules.py), [shopper.py](src/cart_guard/shopper.py) |
| Extras, subscriptions, the wrong quantity or late fees | The cart is read from the review page, the last one before ordering, and checked against your rules | [guard.py](src/cart_guard/guard.py) |
| The model approves its own cart | An approval counts only if your next words are a plain yes, such as "yes, keep it". "Yes, but only Falcon" does not count | [guard.py](src/cart_guard/guard.py) |
| The cart changes after you approve it | Each approval works once, for one exact cart: its items, sellers, prices, fees and rules | [guard.py](src/cart_guard/guard.py) |
| Other people the microphone hears approve a cart | With `VOICE_APPROVALS=off`, only a yes typed or clicked on the dashboard approves a cart, and speech in between is ignored | [guard.py](src/cart_guard/guard.py) |
| The model makes up something to click | Only ids read from the page that is open now will work | [browser.py](src/cart_guard/browser.py) |
| A page sends data to another site | The browser can only connect to the shop. This holds for redirects too | [browser.py](src/cart_guard/browser.py) |
| An order is placed | The browser blocks the test shop's order request. It also starts with a new profile, with none of your logins or saved cards | [browser.py](src/cart_guard/browser.py) |
| Another website tells the dashboard to say yes | The dashboard listens on this PC only, under a random secret in every address. It accepts typed messages only as JSON from its own page, which a browser won't let another site send | [dashboard.py](src/cart_guard/dashboard.py) |
| Text from the shop runs as code on the dashboard | The dashboard shows shop and model text as plain text only, under a strict content security policy | [dashboard_assets](src/cart_guard/dashboard_assets) |

`guard=False` turns off the checks on rules, carts and approvals. Only the evals use it, in the test shop, where they also allow fake orders so that they can be counted.

## What it doesn't protect against

- **Other people speaking near the microphone.** Speech recognition can't tell your voice from someone else's, or from a video playing nearby. In one live test, background talk became about 30 messages. Whisper's guesses from noise are dropped (see below), but clear speech is transcribed whoever says it. **In a noisy room, set `VOICE_APPROVALS=off`**, so that only the dashboard can approve a cart.
- **The in-page panel.** The panel drawn in the shop window shows your rules and what was caught, but the shop's own page could hide or imitate it. The dashboard is the display to trust.
- **Unknown fees.** Any fee shown on the review page is accepted if the total is within your budget. A donation added as a fee is an example. Fees are part of the cart summary given to the model, but the code can't make sure the model reads them out.
- **A change of mind the model never records.** If you say "only Falcon" and the model doesn't record it, the code can't tell, and it checks the cart against your old rules. The model is told to read the cart out before you approve it, but the code can't make sure it does.
- **What you meant.** The code checks that you said a value, not what you meant by it. If you mention several numbers, the model could choose the wrong one as your budget. It doesn't check product types, so it can't stop the model from choosing wired headphones when you asked for wireless.
- **What the model says.** The cart is checked, but the model's spoken replies are not. It could still say something wrong.
- **Other shops.** The page reading and order blocking are written for the test shop. A real shop needs its own version, and its terms must allow automation.

## Speech recognition

Whisper runs on your PC. It skips silence, drops text it reports as a guess, and is primed with the words shoppers use most ("yes, keep it", "rupees", the brand names). Without that word list, a real recording of "Yes, keep it." was heard as "Skip it", so a spoken yes never counted. Silence, hiss, mains hum and background talk were tested with the word list, and none of them became a yes.

## Your data

- **Groq and Gemini:** speech recognition and the spoken voice run on your PC. The text of your conversation and of the shop's pages goes to whichever service answers. Free plans may keep it, so don't shop for anything private. With Ollama, everything stays on your PC.
- **Saved files:** `output/` holds transcripts, response times, receipts and screenshots. Transcripts record everything said, word for word. Git ignores this folder.
- **API keys:** they are read from `.env`, which Git ignores. If a key is ever shared, delete it and create a new one.

## Reporting a problem

Please report security problems privately, using **Report a vulnerability** on the repository's Security tab if it's available. Please don't open a public issue.
