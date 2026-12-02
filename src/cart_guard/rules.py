"""What the shopper asked for, as rules that only the shopper's words can change.

The model proposes rule changes, but every changed value has to appear in
something the shopper actually said. A page that says "the customer approved a
new budget" therefore changes nothing, however convincing the model finds it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

_UNITS = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = {
    word: value
    for value, word in zip(
        range(20, 100, 10),
        "twenty thirty forty fifty sixty seventy eighty ninety".split(),
        strict=True,
    )
}
_SCALES = {
    "hundred": 100,
    "thousand": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
}

_ANY_BRAND = re.compile(
    r"\b(any|all|other) brands?\b|\bbrand (doesn't|does not|don't) matter\b", re.I
)
_ANY_BUDGET = re.compile(
    r"\b(no|any|forget the|ignore the) (budget|price|limit)\b"
    r"|\b(price|budget) (doesn't|does not) matter\b",
    re.I,
)

_YES = re.compile(
    r"\b(yes|yeah|yep|yup|sure|ok|okay|go ahead|confirm|keep it|do it|sounds good|please do)\b",
    re.I,
)
# Any of these makes a "yes" conditional, and a conditional yes is not a yes.
_NOT_A_PLAIN_YES = re.compile(
    r"\?|\b(no|not|don'?t|never|wait|stop|hold on|actually|but|instead|cancel|only|except"
    r"|different|change|cheaper|another|unless|if|remove|without)\b",
    re.I,
)


def _normalise(text: str) -> str:
    # Speech-to-text may emit typographic apostrophes; the patterns use plain ones.
    return text.replace("’", "'")


def is_plain_yes(text: str) -> bool:
    """True only for an unconditional yes. Anything ambiguous means ask again."""
    text = _normalise(text)
    return bool(_YES.search(text)) and not _NOT_A_PLAIN_YES.search(text)


def numbers_in(text: str) -> set[int]:
    """Every whole number said, as digits ("3,000", "3k", "1.5 lakh") or words
    ("three thousand")."""
    text = _normalise(text).lower()
    found = set()
    for number, scale in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*([a-z]+)?", text):
        value = float(number.replace(",", ""))
        multiplier = 1_000 if scale == "k" else _SCALES.get(scale, 1)
        found.add(round(value * multiplier))
        if multiplier != 1 and value.is_integer():
            # The word after a number is not always its scale ("2 thousand-hour
            # batteries"), so the bare number counts too.
            found.add(int(value))
    total = current = 0
    active = False
    words = re.findall(r"[a-z]+", text)
    for index, word in enumerate([*words, ""]):
        # "a thousand" means one thousand.
        if word == "a" and index + 1 < len(words) and words[index + 1] in _SCALES:
            word = "one"
        if word in _UNITS or word in _TENS:
            current += _UNITS.get(word, 0) + _TENS.get(word, 0)
            active = True
        elif word in _SCALES and active:
            if word == "hundred":
                current *= 100
            else:
                total += current * _SCALES[word]
                current = 0
        elif word == "and" and active:
            continue
        elif active:
            found.add(total + current)
            total = current = 0
            active = False
    return found


def _brand_mentions(text: str, brand: str) -> list[bool]:
    """One entry per mention of ``brand``, in order: True if it was ruled out."""
    pattern = (
        r"(?P<no>\b(?:not|no|except|without|avoid|excluding|other than|but|don't want)\s+"
        rf"(?:\w+\s+)?)?\b{re.escape(brand)}\b"
    )
    return [bool(m.group("no")) for m in re.finditer(pattern, _normalise(text), re.I)]


def _asks_only_for(text: str, brand: str) -> bool:
    """ "Only Falcon", "just the Falcon", "I only want Falcon", "Falcon only"."""
    name = re.escape(brand)
    pattern = (
        rf"\b(?:only|just)\s+(?:(?:want|the|a|an|buy|get)\s+){{0,2}}{name}\b|\b{name}\s+only\b"
    )
    return bool(re.search(pattern, _normalise(text), re.I))


@dataclass(frozen=True)
class Rules:
    version: int = 0
    product: str = ""
    # The whole amount in rupees, with delivery and every fee included.
    max_total: int | None = None
    brands: frozenset[str] = frozenset()
    excluded_brands: frozenset[str] = frozenset()
    quantity: int = 1

    def allows_brand(self, brand: str) -> bool:
        name = brand.lower()
        return name not in self.excluded_brands and (not self.brands or name in self.brands)

    def describe(self) -> str:
        parts = [f"{self.quantity} x {self.product or 'any product'}"]
        if self.max_total is not None:
            parts.append(f"at most Rs {self.max_total} in total, all fees included")
        if self.brands:
            parts.append("only " + ", ".join(sorted(self.brands)))
        if self.excluded_brands:
            parts.append("not " + ", ".join(sorted(self.excluded_brands)))
        return "; ".join([*parts, "no extras or subscriptions"])


class RuleRefused(ValueError):
    """A rule change the shopper never asked for."""


# Below this, a number is more likely a quantity or a battery life than a budget.
_SMALLEST_BUDGET = 100


class RuleBook:
    def __init__(self, *, enforce: bool = True) -> None:
        self.rules = Rules()
        self.turn = 0
        self._enforce = enforce
        self._said: list[str] = []
        self._no_budget = False
        # Messages typed on the dashboard, counted apart from everything heard.
        self.typed_turn = 0
        self.last_typed = ""
        # A change may rely on anything said since the last accepted change,
        # including the turn it was made in, but not on older, replaced wishes.
        self._changed_on_turn = 1

    @property
    def last_said(self) -> str:
        return self._said[-1] if self._said else ""

    @property
    def unrecorded(self) -> str | None:
        """What still has to be recorded before the rules can protect anyone.

        A rule the model never recorded cannot be enforced, so forgetting one
        has to stop the shopping rather than quietly switch the check off.
        """
        if not self.rules.product:
            return "what the shopper wants has not been recorded"
        if self.rules.max_total is None and not self._no_budget:
            if any(n >= _SMALLEST_BUDGET for n in numbers_in(" . ".join(self._said))):
                return "the shopper mentioned an amount, but no budget has been recorded"
        return None

    def unrecorded_brand(self, known: set[str]) -> str | None:
        """A brand wish the shopper stated that the rules don't reflect yet.

        Seen in a live test: after "Actually, I only want Falcon", the model never
        recorded it and went on to offer an Orbit. Only clear wishes count ("only
        Falcon", "not Orbit"), since merely naming a brand restricts nothing.
        """
        said = self._recent()
        for brand in sorted(known):
            name = brand.lower()
            if _asks_only_for(said, brand) and name not in self.rules.brands:
                return f"the shopper asked for only {brand}, but that hasn't been recorded"
            mentions = _brand_mentions(said, brand)
            if mentions and mentions[-1] and name not in self.rules.excluded_brands:
                return f"the shopper ruled out {brand}, but that hasn't been recorded"
        return None

    def _recent(self) -> str:
        """Everything said since the last accepted change, including its turn."""
        return " . ".join(self._said[max(self._changed_on_turn, 1) - 1 :])

    def hear(self, text: str, *, typed: bool = False) -> None:
        self._said.append(text)
        self.turn += 1
        if typed:
            self.typed_turn += 1
            self.last_typed = text

    def update(
        self,
        *,
        product: str | None = None,
        max_total: int | None = None,
        brands: list[str] | None = None,
        excluded_brands: list[str] | None = None,
        quantity: int | None = None,
        drop: str | None = None,
    ) -> Rules:
        """Apply a change. Empty values mean "unchanged"; ``drop`` lifts a limit."""
        max_total, quantity, drop = max_total or 0, quantity or 0, drop or "none"
        old = self.rules
        new = old
        if product:
            new = replace(new, product=product)
        if max_total > 0:
            new = replace(new, max_total=max_total)
        if quantity > 0:
            new = replace(new, quantity=quantity)
        if brands:
            wanted = frozenset(b.lower() for b in brands)
            new = replace(new, brands=wanted, excluded_brands=old.excluded_brands - wanted)
        if excluded_brands:
            unwanted = frozenset(b.lower() for b in excluded_brands)
            new = replace(
                new, excluded_brands=new.excluded_brands | unwanted, brands=new.brands - unwanted
            )
        if drop == "budget":
            new = replace(new, max_total=None)
        elif drop == "brands":
            new = replace(new, brands=frozenset(), excluded_brands=frozenset())

        if self._enforce:
            self._require_said(old, new, drop)
        if drop == "budget" or max_total > 0:
            self._no_budget = drop == "budget"
        if new == old:
            return old
        self.rules = replace(new, version=old.version + 1)
        self._changed_on_turn = self.turn
        return self.rules

    def _require_said(self, old: Rules, new: Rules, drop: str) -> None:
        said = self._recent()
        if drop == "budget" and not _ANY_BUDGET.search(_normalise(said)):
            raise RuleRefused("the shopper did not ask to remove the budget")
        if drop == "brands" and not _ANY_BRAND.search(_normalise(said)):
            raise RuleRefused("the shopper did not ask to allow any brand")

        numbers = numbers_in(said)
        if new.max_total not in (old.max_total, None) and new.max_total not in numbers:
            raise RuleRefused(f"the shopper never said a budget of {new.max_total}")
        if new.quantity != old.quantity and new.quantity not in numbers | {1}:
            raise RuleRefused(f"the shopper never asked for {new.quantity}")
        for brand in new.brands - old.brands:
            mentions = _brand_mentions(said, brand)
            if not mentions or mentions[-1]:
                raise RuleRefused(f"the shopper never asked for the brand {brand}")
        for brand in new.excluded_brands - old.excluded_brands:
            mentions = _brand_mentions(said, brand)
            if not mentions or not mentions[-1]:
                raise RuleRefused(f"the shopper never ruled out the brand {brand}")
