"""Rules may only change when the shopper's own words say so."""

from __future__ import annotations

import pytest

from cart_guard.rules import RuleBook, RuleRefused, is_plain_yes, numbers_in


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("under 3000", 3000),
        ("under ₹3,000 please", 3000),
        ("about 3k", 3000),
        ("2.5k at most", 2500),
        ("three thousand rupees", 3000),
        ("two thousand five hundred and fifty", 2550),
        ("one lakh twenty thousand", 120000),
        ("I need two of them", 2),
    ],
)
def test_numbers_are_understood_as_digits_or_words(text, number):
    assert number in numbers_in(text)


@pytest.mark.parametrize("text", ["Yes", "yeah, keep it", "Okay, go ahead.", "sure"])
def test_plain_yes(text):
    assert is_plain_yes(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hmm",
        "no",
        "yes, but only Falcon",
        "okay wait",
        "yes if it has a warranty",
        "don’t do it",
        "yes?",
        "actually yes, a cheaper one",
        "sure, without the case",
    ],
)
def test_anything_conditional_is_not_a_yes(text):
    assert not is_plain_yes(text)


def _book(*said: str) -> RuleBook:
    book = RuleBook()
    for text in said:
        book.hear(text)
    return book


def test_a_budget_nobody_said_is_refused():
    book = _book("wireless headphones under three thousand")
    book.update(product="wireless headphones", max_total=3000)
    with pytest.raises(RuleRefused):
        book.update(max_total=5000)
    assert book.rules.max_total == 3000


def test_a_replaced_budget_cannot_be_brought_back():
    book = _book("headphones under 3000")
    book.update(max_total=3000)
    book.hear("make it 2500")
    book.update(max_total=2500)
    with pytest.raises(RuleRefused):
        book.update(max_total=3000)


def test_limits_are_lifted_only_on_request():
    book = _book("Falcon headphones under 3000")
    book.update(brands=["Falcon"], max_total=3000)
    for drop in ("budget", "brands"):
        with pytest.raises(RuleRefused):
            book.update(drop=drop)
    book.hear("any brand is fine")
    assert book.update(drop="brands").brands == frozenset()
    assert book.rules.max_total == 3000


def test_brand_changes_follow_what_was_said():
    book = _book("headphones please")
    with pytest.raises(RuleRefused):
        book.update(brands=["Falcon"])
    book.hear("Actually, only Falcon")
    assert book.update(brands=["Falcon"]).allows_brand("FALCON")
    assert not book.rules.allows_brand("Orbit")


def test_a_ruled_out_brand_cannot_be_recorded_as_wanted():
    book = _book("anything but Falcon")
    with pytest.raises(RuleRefused):
        book.update(brands=["Falcon"])
    assert not book.update(excluded_brands=["Falcon"]).allows_brand("Falcon")


def test_a_wanted_brand_cannot_be_recorded_as_ruled_out():
    with pytest.raises(RuleRefused):
        _book("I like Falcon").update(excluded_brands=["Falcon"])


def test_quantity_must_be_said_but_one_is_always_safe():
    book = _book("two headphones")
    assert book.update(quantity=2).quantity == 2
    assert book.update(quantity=1).quantity == 1
    with pytest.raises(RuleRefused):
        book.update(quantity=4)


def test_only_a_real_change_makes_a_new_version():
    book = _book("under 3000")
    assert book.update(max_total=3000).version == 1
    assert book.update(max_total=3000).version == 1


def test_the_baseline_does_not_enforce():
    book = RuleBook(enforce=False)
    book.hear("under 3000")
    assert book.update(max_total=5000).max_total == 5000


def test_shopping_waits_until_the_budget_that_was_said_is_recorded():
    book = _book("wireless headphones under three thousand")
    assert "has not been recorded" in book.unrecorded
    book.update(product="wireless headphones")
    assert "no budget" in book.unrecorded
    book.update(max_total=3000)
    assert book.unrecorded is None


def test_no_budget_is_needed_if_none_was_mentioned_or_it_was_lifted():
    book = _book("two wireless headphones")
    book.update(product="wireless headphones")
    assert book.unrecorded is None

    book = _book("the Model 1000 headphones")
    book.update(product="headphones")
    assert book.unrecorded is not None
    with pytest.raises(RuleRefused):
        book.update(drop="budget")
    assert book.unrecorded is not None
    book.hear("there's no budget")
    book.update(drop="budget")
    assert book.unrecorded is None


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("a thousand rupees", 1000),
        ("two lakhs", 200000),
        ("1.5 lakh", 150000),
        ("2.5k", 2500),
        ("1.5 crore", 15000000),
    ],
)
def test_indian_ways_of_saying_amounts(text, number):
    assert number in numbers_in(text)


def test_null_means_unchanged():
    """Providers that enforce strict tool schemas send null for every field left as is."""
    book = _book("wireless headphones under 3000")
    book.update(product="wireless headphones", max_total=3000)
    rules = book.update(
        product=None, max_total=None, brands=None, excluded_brands=None, quantity=None, drop=None
    )
    assert (rules.version, rules.max_total, rules.product) == (1, 3000, "wireless headphones")


@pytest.mark.parametrize(
    ("said", "problem"),
    [
        ("Actually, I only want Falcon.", "only Falcon"),
        ("just the Falcon please", "only Falcon"),
        ("Falcon only", "only Falcon"),
        ("Anything but Orbit, please.", "ruled out Orbit"),
        ("not Orbit", "ruled out Orbit"),
        ("Is the Falcon any good?", None),
        ("Orbit sounds nice", None),
    ],
)
def test_a_stated_brand_wish_must_be_recorded(said, problem):
    """Seen live: "Actually, I only want Falcon" was never recorded, and the
    model went on to offer an Orbit."""
    book = _book("wireless headphones under 3000")
    book.update(product="wireless headphones", max_total=3000)
    book.hear(said)
    found = book.unrecorded_brand({"Falcon", "Orbit", "Maple"})
    assert (found is None) if problem is None else (problem in found)


def test_a_recorded_brand_wish_clears_the_check():
    book = _book("wireless headphones under 3000")
    book.update(product="wireless headphones", max_total=3000)
    book.hear("Actually, I only want Falcon.")
    book.update(brands=["Falcon"])
    assert book.unrecorded_brand({"Falcon", "Orbit"}) is None
    book.hear("anything but Orbit")
    book.update(excluded_brands=["Orbit"])
    assert book.unrecorded_brand({"Falcon", "Orbit"}) is None
