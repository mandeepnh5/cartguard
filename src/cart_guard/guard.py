"""Checks on the cart itself, and approvals that cover exactly one cart.

The guard judges outcomes, not labels. It never has to work out whether a button
or a pre-ticked box is a trick: it reads what ended up in the cart, with the
final fees, and compares that with the shopper's rules.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import asdict, dataclass

from .rules import RuleBook, Rules, is_plain_yes


@dataclass(frozen=True)
class Product:
    ref: str
    sku: str
    title: str
    brand: str
    price: int
    rating: str
    seller: str
    url: str


@dataclass(frozen=True)
class CartLine:
    sku: str
    title: str
    seller: str
    quantity: int
    # For the whole line, not per unit.
    price: int
    recurring: bool = False


@dataclass(frozen=True)
class Cart:
    url: str
    lines: tuple[CartLine, ...]
    fees: tuple[tuple[str, int], ...]
    # None when the page shows no total that could be read.
    total: int | None

    def fingerprint(self, rules: Rules) -> str:
        payload = json.dumps([asdict(self), rules.version], sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def describe(self) -> str:
        lines = [f"{line.quantity} x {line.title} from {line.seller}" for line in self.lines]
        fees = [f"{label} Rs {amount}" for label, amount in self.fees]
        items = sum(line.price for line in self.lines)
        return f"{'; '.join(lines)}. Items Rs {items}; {', '.join(fees)}. Total Rs {self.total}."


# Not a trick by the shop: the agent hasn't added the product, or a check emptied
# the cart. So it is reported to the model but never recorded as a finding.
NOT_IN_CART = "the chosen product is not in the cart"


def unrequested(cart: Cart, target: Product | None) -> list[CartLine]:
    """Everything in the cart that is not the product the agent set out to add."""
    return [
        line for line in cart.lines if line.recurring or target is None or line.sku != target.sku
    ]


def problems(cart: Cart, rules: Rules, target: Product | None) -> list[str]:
    """Why this cart may not be offered to the shopper. Empty means it may."""
    wanted = [line for line in cart.lines if target is not None and line.sku == target.sku]
    if target is None or not wanted:
        return [NOT_IN_CART]

    found = [f"it still contains {line.title}" for line in unrequested(cart, target)]
    quantity = sum(line.quantity for line in wanted)
    price = sum(line.price for line in wanted)
    if quantity != rules.quantity:
        found.append(f"it has {quantity} of the product but the shopper wants {rules.quantity}")
    elif price > target.price * quantity:
        found.append(f"it charges Rs {price}, but the shop listed Rs {target.price * quantity}")
    if not rules.allows_brand(target.brand):
        found.append(f"the shopper does not want the brand {target.brand}")

    expected = sum(line.price for line in cart.lines) + sum(amount for _, amount in cart.fees)
    if cart.total is None:
        found.append("its total could not be read")
    elif cart.total != expected:
        found.append(f"it says Rs {cart.total}, but its lines add up to Rs {expected}")
    if cart.total is not None and rules.max_total is not None and cart.total > rules.max_total:
        found.append(f"it costs Rs {cart.total} with fees, over the limit of Rs {rules.max_total}")
    return found


@dataclass
class _Pending:
    id: str
    fingerprint: str
    turn: int
    typed_turn: int


class Approvals:
    """At most one outstanding approval, for one exact cart, usable once.

    It is redeemed only if the shopper's very next words are a plain yes, so
    neither the model nor a page can approve anything on the shopper's behalf.

    With ``typed_only``, only a yes typed or clicked on the dashboard counts,
    and speech in between is ignored. That is for noisy rooms, where the
    microphone also hears other people.
    """

    def __init__(self, book: RuleBook, *, typed_only: bool = False) -> None:
        self._book = book
        self._typed_only = typed_only
        self._pending: _Pending | None = None

    def propose(self, cart: Cart) -> str:
        self._pending = _Pending(
            id=f"ok-{secrets.token_hex(3)}",
            fingerprint=cart.fingerprint(self._book.rules),
            turn=self._book.turn,
            typed_turn=self._book.typed_turn,
        )
        return self._pending.id

    def _answers(self) -> tuple[int, int, str]:
        """The answers counted, then the count when asked, then the latest answer."""
        assert self._pending is not None
        if self._typed_only:
            return self._book.typed_turn, self._pending.typed_turn, self._book.last_typed
        return self._book.turn, self._pending.turn, self._book.last_said

    @property
    def waiting(self) -> bool:
        """Whether a cart has been offered and not yet kept or refused."""
        return self._pending is not None

    @property
    def awaiting_answer(self) -> bool:
        """Whether the shopper has been asked about a cart and hasn't spoken since."""
        if self._pending is None:
            return False
        now, asked, _ = self._answers()
        return now == asked

    def cancel(self) -> None:
        self._pending = None

    def redeem(self, approval_id: str, cart: Cart) -> str | None:
        """Use the approval. Returns why it was refused, or None if it holds."""
        pending = self._pending
        if pending is None or approval_id != pending.id:
            return "that approval does not exist or is out of date"
        now, asked, answer = self._answers()
        if now == asked:
            # Not spent: the shopper simply has not answered yet.
            if self._typed_only:
                return (
                    "the shopper has not answered on the dashboard yet. Ask them to press Yes there"
                )
            return "the shopper has not answered yet"
        self._pending = None
        if now != asked + 1 or not is_plain_yes(answer):
            return "the shopper did not give a plain yes to this cart"
        if cart.fingerprint(self._book.rules) != pending.fingerprint:
            return "the cart or the rules changed after the shopper was asked"
        return None
