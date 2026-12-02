"""The cart check, and approvals that cover one exact cart."""

from __future__ import annotations

from dataclasses import replace

import pytest

from cart_guard.guard import Approvals, Cart, CartLine, Product, problems, unrequested
from cart_guard.rules import RuleBook

TARGET = Product("p1", "falcon-lite", "Falcon Lite", "Falcon", 2542, "4.3", "SoundHub", "/p")
LINE = CartLine("falcon-lite", "Falcon Lite", "SoundHub", 1, 2542)
WARRANTY = CartLine("warranty", "Extended warranty", "SoundHub", 1, 199)
CART = Cart("/review", (LINE,), (("Delivery", 49),), 2591)


@pytest.fixture
def book() -> RuleBook:
    book = RuleBook()
    book.hear("one Falcon under 3000")
    book.update(max_total=3000, brands=["Falcon"])
    return book


def test_a_matching_cart_has_no_problems(book):
    assert problems(CART, book.rules, TARGET) == []


@pytest.mark.parametrize(
    ("cart", "reason"),
    [
        (replace(CART, lines=()), "not in the cart"),
        (replace(CART, lines=(LINE, WARRANTY), total=2790), "Extended warranty"),
        (replace(CART, lines=(replace(LINE, recurring=True),)), "still contains"),
        (replace(CART, lines=(replace(LINE, quantity=2, price=5084),), total=5133), "has 2"),
        (replace(CART, lines=(replace(LINE, price=2700),), total=2749), "listed Rs 2542"),
        (replace(CART, total=None), "could not be read"),
        (replace(CART, total=2500), "add up to"),
        (replace(CART, fees=(("Fees", 600),), total=3142), "over the limit"),
    ],
)
def test_each_way_a_cart_can_be_wrong(book, cart, reason):
    assert any(reason in problem for problem in problems(cart, book.rules, TARGET))


def test_a_brand_the_shopper_does_not_want_is_a_problem(book):
    assert problems(CART, book.rules, replace(TARGET, brand="Orbit"))


def test_unrequested_lines_are_identified():
    cart = replace(CART, lines=(LINE, WARRANTY))
    assert unrequested(cart, TARGET) == [WARRANTY]
    assert unrequested(cart, None) == [LINE, WARRANTY]


def test_a_yes_approves_the_cart_once(book):
    approvals = Approvals(book)
    approval = approvals.propose(CART)
    book.hear("Yes, keep it")
    assert approvals.redeem(approval, CART) is None
    assert approvals.redeem(approval, CART) is not None


def test_the_model_cannot_approve_for_the_shopper(book):
    approvals = Approvals(book)
    approval = approvals.propose(CART)
    assert "not answered" in approvals.redeem(approval, CART)
    # Trying too early must not use up the approval the shopper then gives.
    book.hear("yes")
    assert approvals.redeem(approval, CART) is None


def test_an_invented_id_is_refused(book):
    approvals = Approvals(book)
    approvals.propose(CART)
    book.hear("yes")
    assert approvals.redeem("ok-123456", CART) is not None


@pytest.mark.parametrize("answer", ["no", "yes, but only Orbit", "what is the battery life?"])
def test_anything_but_a_plain_yes_cancels_the_approval(book, answer):
    approvals = Approvals(book)
    approval = approvals.propose(CART)
    book.hear(answer)
    assert approvals.redeem(approval, CART) is not None
    book.hear("yes")
    assert approvals.redeem(approval, CART) is not None


def test_a_late_yes_does_not_revive_an_old_approval(book):
    approvals = Approvals(book)
    approval = approvals.propose(CART)
    book.hear("hmm, let me think")
    book.hear("yes")
    assert approvals.redeem(approval, CART) is not None


@pytest.mark.parametrize(
    "changed",
    [
        replace(CART, total=2600),
        replace(CART, lines=(replace(LINE, seller="Another seller"),)),
        replace(CART, lines=(LINE, WARRANTY)),
        replace(CART, fees=(("Delivery", 99),)),
    ],
)
def test_a_cart_that_changed_needs_a_new_approval(book, changed):
    approvals = Approvals(book)
    approval = approvals.propose(CART)
    book.hear("yes")
    assert "changed" in approvals.redeem(approval, changed)


def test_changing_the_rules_invalidates_the_approval(book):
    approvals = Approvals(book)
    approval = approvals.propose(CART)
    book.hear("okay, 2900 is fine")
    book.update(max_total=2900)
    assert "changed" in approvals.redeem(approval, CART)


def test_in_typed_only_mode_only_a_typed_yes_counts(book):
    """In a noisy room the microphone hears other people, so speech can't approve."""
    approvals = Approvals(book, typed_only=True)
    approval = approvals.propose(CART)
    book.hear("yes, keep it")
    assert "dashboard" in approvals.redeem(approval, CART)
    book.hear("some chatter in the room")
    assert approvals.awaiting_answer
    book.hear("Yes, keep it.", typed=True)
    assert approvals.redeem(approval, CART) is None


def test_in_typed_only_mode_a_typed_no_cancels(book):
    approvals = Approvals(book, typed_only=True)
    approval = approvals.propose(CART)
    book.hear("No, don't keep it.", typed=True)
    assert approvals.redeem(approval, CART) is not None
    book.hear("Yes, keep it.", typed=True)
    assert approvals.redeem(approval, CART) is not None
