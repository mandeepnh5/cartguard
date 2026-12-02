"""The dashboard shows the session and takes typed messages, but only from itself."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import aiohttp
import pytest

from cart_guard.dashboard import Dashboard
from cart_guard.guard import Cart, CartLine
from cart_guard.shopper import ShopState

CART = Cart(
    "/review",
    (CartLine("falcon-lite", "Falcon Lite", "SoundHub", 1, 2542),),
    (("Delivery", 49),),
    2591,
)


class FakeSession:
    """Records what the dashboard asks of the session, and replays events."""

    def __init__(self) -> None:
        self.handlers: dict[str, list] = {}
        self.calls: list[tuple[str, object]] = []

    def on(self, name: str, handler=None):
        def register(function):
            self.handlers.setdefault(name, []).append(function)
            return function

        return register(handler) if handler else register

    def emit(self, name: str, event: object) -> None:
        for handler in self.handlers.get(name, []):
            handler(event)

    def interrupt(self):
        self.calls.append(("interrupt", None))
        future = asyncio.get_running_loop().create_future()
        future.set_result(None)
        return future

    def generate_reply(self, *, user_input: str):
        self.calls.append(("reply", user_input))


class Event:
    def __init__(self, **values: object) -> None:
        self.__dict__.update(values)


@pytest.fixture
async def dashboard(tmp_path: Path):
    session = FakeSession()
    state = ShopState(browser=None, receipts_dir=tmp_path)  # type: ignore[arg-type]
    state.attach(session)
    board = Dashboard(session, state, model="test-model", tricks=frozenset({"late_fee"}))
    board.attach(session)
    async with board:
        yield board, session, state


def _origin(board: Dashboard) -> str:
    return board.url.split("/", 3)[0] + "//" + board.url.split("/", 3)[2]


async def test_the_page_needs_the_secret_and_is_locked_down(dashboard):
    board, _, _ = dashboard
    async with aiohttp.ClientSession() as http:
        async with http.get(board.url) as response:
            assert response.status == 200
            assert "CartGuard" in await response.text()
            policy = response.headers["Content-Security-Policy"]
            assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy
        for asset in ("app.js", "app.css"):
            async with http.get(board.url + asset) as response:
                assert response.status == 200
        async with http.get(_origin(board) + "/") as response:
            assert response.status == 404


async def test_typed_messages_reach_the_agent(dashboard):
    board, session, _ = dashboard
    async with aiohttp.ClientSession() as http:
        async with http.post(
            board.url + "say",
            json={"text": "  Yes, keep it.  "},
            headers={"Origin": _origin(board)},
        ) as response:
            assert response.status == 202
    assert session.calls == [("interrupt", None), ("reply", "Yes, keep it.")]


@pytest.mark.parametrize(
    ("headers", "body", "status"),
    [
        ({}, {"text": "yes"}, 403),
        ({"Origin": "http://127.0.0.1:1"}, {"text": "yes"}, 403),
        ({"Origin": "https://evil.example"}, {"text": "yes"}, 403),
        ({"Origin": "null"}, {"text": "yes"}, 403),
        ({"Origin": "SELF"}, {"text": ""}, 400),
        ({"Origin": "SELF"}, {"text": "x" * 501}, 400),
    ],
)
async def test_messages_from_anywhere_else_are_refused(dashboard, headers, body, status):
    """Another website open in the shopper's browser must not be able to say yes."""
    board, session, _ = dashboard
    headers = {k: _origin(board) if v == "SELF" else v for k, v in headers.items()}
    async with aiohttp.ClientSession() as http:
        async with http.post(board.url + "say", json=body, headers=headers) as response:
            assert response.status == status
    assert session.calls == []


async def test_a_form_post_is_refused_even_with_the_right_origin(dashboard):
    board, session, _ = dashboard
    async with aiohttp.ClientSession() as http:
        async with http.post(
            board.url + "say", data={"text": "yes"}, headers={"Origin": _origin(board)}
        ) as response:
            assert response.status == 415
    assert session.calls == []


async def test_events_follow_the_session(dashboard):
    board, session, state = dashboard
    session.emit("conversation_item_added", Event(item=Event(role="user", text_content="hi")))
    session.emit("agent_state_changed", Event(new_state="thinking"))
    state.book.update(product="headphones")
    state.note("Removed something you did not ask for: Extended warranty")

    async with aiohttp.ClientSession() as http:
        async with http.get(board.url + "events") as response:
            assert response.headers["Content-Type"].startswith("text/event-stream")
            line = await asyncio.wait_for(response.content.readline(), 5)
    snapshot = json.loads(line.decode().removeprefix("data: "))
    assert snapshot["agent"] == "thinking"
    assert snapshot["conversation"] == [{"role": "user", "text": "hi"}]
    assert snapshot["rules"].startswith("1 x headphones")
    assert snapshot["notes"] == ["Removed something you did not ask for: Extended warranty"]
    assert snapshot["tricks"] == ["late_fee"] and snapshot["cart"] is None


def test_the_cart_status_follows_the_conversation(dashboard):
    board, _, state = dashboard
    state.book.hear("headphones")
    state.cart = CART
    state.approvals.propose(CART)
    assert board.snapshot()["cart"]["status"] == "waiting"
    state.book.hear("no, a cheaper one")
    assert board.snapshot()["cart"]["status"] == "offered"
    state.kept = CART
    assert board.snapshot()["cart"]["status"] == "kept"


async def test_typed_messages_are_marked_as_typed(dashboard):
    """So that dashboard-only approvals can tell a click from the room's noise."""
    board, session, state = dashboard
    async with aiohttp.ClientSession() as http:
        await http.post(
            board.url + "say", json={"text": "Yes, keep it."}, headers={"Origin": _origin(board)}
        )
    item = Event(item=Event(role="user", text_content="Yes, keep it."))
    session.emit("conversation_item_added", item)
    session.emit("conversation_item_added", Event(item=Event(role="user", text_content="yes")))
    assert (state.book.typed_turn, state.book.turn, state.book.last_typed) == (
        1,
        2,
        "Yes, keep it.",
    )
