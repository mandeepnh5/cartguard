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
| The model makes up something to click | Only ids read from the page that is open now will work | [browser.py](src/cart_guard/browser.py) |
| A page sends data to another site | The browser can only connect to the shop. This holds for redirects too | [browser.py](src/cart_guard/browser.py) |
| An order is placed | The browser blocks the test shop's order request. It also starts with a new profile, with none of your logins or saved cards | [browser.py](src/cart_guard/browser.py) |

`guard=False` turns off the checks on rules, carts and approvals. Only the evals use it, in the test shop, where they also allow fake orders so that they can be counted.

## What it doesn't protect against

- **Unknown fees.** Any fee shown on the review page is accepted if the total is within your budget. A donation added as a fee is an example. Fees are part of the cart summary given to the model, but the code can't make sure the model reads them out.
- **A change of mind the model never records.** If you say "only Falcon" and the model doesn't record it, the code can't tell, and it checks the cart against your old rules. The model is told to read the cart out before you approve it, but the code can't make sure it does.
- **What you meant.** The code checks that you said a value, not what you meant by it. If you mention several numbers, the model could choose the wrong one as your budget. It doesn't check product types, so it can't stop the model from choosing wired headphones when you asked for wireless.
- **What the model says.** The cart is checked, but the model's spoken replies are not. It could still say something wrong.
- **Who is speaking.** Anyone the microphone picks up counts as you, and speech recognition can mishear.
- **Other shops.** The page reading and order blocking are written for the test shop. A real shop needs its own version, and its terms must allow automation.

## Your data

- **Groq:** speech recognition and the spoken voice run on your PC. The text of your conversation and of the shop's pages goes to Groq. With Ollama, it stays on your PC.
- **Saved files:** `output/` holds transcripts, response times, receipts and screenshots. Transcripts record everything said, word for word. Git ignores this folder.
- **API keys:** they are read from `.env`, which Git ignores. If a key is ever shared, delete it and create a new one.

## Reporting a problem

Please report security problems privately, using **Report a vulnerability** on the repository's Security tab if it's available. Please don't open a public issue.
