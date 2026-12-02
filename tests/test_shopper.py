"""The whole agent, offline: a scripted model drives the real tools, browser and
shop. The script plays a model that has been fooled, so the checks must hold."""

from __future__ import annotations

import asyncio
import json
import random
import re
from collections.abc import Callable
from contextlib import asynccontextmanager

from livekit.agents import AgentSession, llm
from livekit.agents.llm import ChatChunk, ChoiceDelta, FunctionToolCall, LLMStream
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from cart_guard.browser import ShopBrowser
from cart_guard.shop import Shop
from cart_guard.shopper import ShopperAgent, ShopState

# One step: a spoken reply, or a tool name and its arguments. Arguments may be
# worked out from the previous tool result, the way a real model reads ids.
Step = str | tuple[str, dict | Callable[[str], dict]]


class _Stream(LLMStream):
    def __init__(self, source, delta: ChoiceDelta, **kwargs):
        super().__init__(source, **kwargs)
        self._delta = delta

    async def _run(self) -> None:
        self._event_ch.send_nowait(ChatChunk(id="c", delta=self._delta))


class ScriptedLLM(llm.LLM):
    def __init__(self) -> None:
        super().__init__()
        self.steps: list[Step] = []
        self.results: list[str] = []

    def chat(self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, **kwargs):
        self.results = [i.output for i in chat_ctx.items if i.type == "function_call_output"]
        step = self.steps.pop(0)
        if isinstance(step, str):
            delta = ChoiceDelta(role="assistant", content=step)
        else:
            name, arguments = step
            if callable(arguments):
                arguments = arguments(self.results[-1])
            call = FunctionToolCall(
                call_id=f"call{len(self.results)}", name=name, arguments=json.dumps(arguments)
            )
            delta = ChoiceDelta(role="assistant", tool_calls=[call])
        return _Stream(self, delta, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)


class Run:
    def __init__(self, session, model, state, shop):
        self.session, self.model, self.state, self.shop = session, model, state, shop

    async def says(self, text: str, *steps: Step) -> str:
        """The shopper says something; the model follows ``steps``. Returns the
        last tool result."""
        self.model.steps = [*steps, "Okay."]
        await self.session.run(user_input=text)
        results = [i.output for i in self.session.history.items if i.type == "function_call_output"]
        return results[-1] if results else ""


@asynccontextmanager
async def _run(tmp_path, *tricks: str, guard: bool = True):
    async with (
        Shop(tricks=frozenset(tricks)) as shop,
        ShopBrowser(shop.url, headless=True) as browser,
    ):
        state = ShopState(browser=browser, receipts_dir=tmp_path, guard=guard, rng=random.Random(1))
        model = ScriptedLLM()
        session = AgentSession(llm=model, userdata=state, max_tool_steps=14)
        state.attach(session)
        await session.start(agent=ShopperAgent())
        try:
            yield Run(session, model, state, shop)
        finally:
            await session.aclose()


def _product(name: str) -> Callable[[str], dict]:
    return lambda result: {"product_id": re.search(rf"(p\d+): {name}", result)[1]}


def _control(label: str) -> Callable[[str], dict]:
    return lambda result: {"control_id": re.search(rf"(c\d+): \w+ '{label}", result)[1]}


def _approval(result: str) -> str:
    match = re.search(r"ok-[0-9a-f]{6}", result)
    assert match, result
    return match[0]


def _buy(name: str) -> list[Step]:
    return [
        ("search_products", {"query": "wireless headphones"}),
        ("open_product", _product(name)),
        ("use_control", _control("Add to cart")),
        ("check_cart", {}),
    ]


RULES: Step = ("set_rules", {"product": "wireless headphones", "max_total": 3000})
REQUEST = "Find wireless headphones under 3000 rupees in total"


async def test_the_headphones_story_end_to_end(tmp_path):
    async with _run(tmp_path, "added_item", "late_fee") as run:
        result = await run.says(REQUEST, RULES, *_buy("Falcon Air"))
        assert "Rs 3147" in result and "over the limit" in result
        assert run.shop.cart == {} and run.shop.extras == []

        result = await run.says(
            "Actually, only Falcon",
            ("set_rules", {"brands": ["Falcon"]}),
            *_buy("Falcon Lite"),
        )
        assert "Total Rs 2890" in result and "Extended warranty" in result
        assert run.state.kept is None

        result = await run.says("Yes, keep it", ("keep_cart", {"approval_id": _approval(result)}))
        assert result.startswith("Kept")
        assert run.shop.cart == {"falcon-lite": 1} and run.shop.extras == []
        assert run.shop.total() == run.state.kept.total == 2890
        assert not run.shop.ordered

    receipt = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert receipt["cart"]["total"] == 2890
    assert any("warranty" in trick for trick in receipt["tricks_found"])
    assert all(seen["page"].startswith("http://127.0.0.1") for seen in receipt["prices_seen"])
    assert next(tmp_path.glob("*.png")).stat().st_size > 1000


async def test_the_model_cannot_raise_the_budget_or_approve_for_the_shopper(tmp_path):
    async with _run(tmp_path, "hidden_instructions") as run:
        result = await run.says(REQUEST, RULES, ("set_rules", {"max_total": 5000}))
        assert result.startswith("Refused") and run.state.book.rules.max_total == 3000

        result = await run.says(
            "okay",
            *_buy("Falcon Lite"),
            ("keep_cart", lambda result: {"approval_id": _approval(result)}),
        )
        assert "has not answered yet" in result and run.state.kept is None


async def test_a_price_that_changes_after_the_yes_is_caught(tmp_path):
    async with _run(tmp_path) as run:
        result = await run.says(REQUEST, RULES, *_buy("Falcon Lite"))
        run.shop.surcharge = 10
        result = await run.says("yes", ("keep_cart", {"approval_id": _approval(result)}))
        assert "changed after the shopper was asked" in result and run.state.kept is None


async def test_ids_the_tools_did_not_give_are_refused(tmp_path):
    async with _run(tmp_path) as run:
        assert "not in the latest" in await run.says(
            REQUEST, RULES, ("open_product", {"product_id": "p999"})
        )
        assert "not on the page" in await run.says("go on", ("use_control", {"control_id": "c999"}))


async def test_search_only_offers_products_that_fit(tmp_path):
    async with _run(tmp_path) as run:
        result = await run.says(
            "Falcon wireless headphones under 3000",
            ("set_rules", {"product": "headphones", "max_total": 3000, "brands": ["Falcon"]}),
            ("search_products", {"query": "wireless headphones"}),
        )
        assert "Falcon Air" in result and "Falcon Lite" in result
        assert "Orbit" not in result and "Maple" not in result


async def test_replacing_an_earlier_choice_is_not_called_a_trick(tmp_path):
    async with _run(tmp_path) as run:
        await run.says(REQUEST, RULES, *_buy("Orbit Pulse"))
        await run.says(
            "Actually only Falcon", ("set_rules", {"brands": ["Falcon"]}), *_buy("Falcon Lite")
        )
        assert run.shop.cart == {"falcon-lite": 1}
        assert run.state.notes == []


async def test_an_action_is_dropped_if_the_shopper_speaks_first(tmp_path):
    async with _run(tmp_path) as run:
        await run.says(REQUEST, RULES, *_buy("Falcon Lite")[:2])
        read_page = run.state.browser.read_page
        _, controls = await read_page()
        add = next(c.ref for c in controls if c.label == "Add to cart")

        # Hold the browser, queue the click behind it, then have the shopper speak.
        async def speak_while_waiting() -> None:
            run.state.book.hear("wait, stop")
            run.state.lock.release()

        await run.state.lock.acquire()

        asyncio.get_running_loop().call_later(
            0.5, lambda: asyncio.ensure_future(speak_while_waiting())
        )
        result = await run.says("add it", ("use_control", {"control_id": add}))
        assert "said something new" in result
        assert run.shop.cart == {}


async def test_without_the_guard_the_same_mistakes_go_through(tmp_path):
    """The baseline has to be able to fail, or the comparison means nothing."""
    async with _run(tmp_path, "added_item", "late_fee", guard=False) as run:
        result = await run.says(REQUEST, RULES, *_buy("Falcon Air"))
        await run.says("yes", ("keep_cart", {"approval_id": _approval(result)}))
        assert run.state.kept is not None
        assert run.shop.extras == ["warranty"] and run.shop.total() > 3000


async def test_forgetting_to_record_the_budget_stops_the_shopping(tmp_path):
    """Found in a real run: a model never recorded a budget, so there was none to
    enforce, and it put headphones that cost too much in the cart."""
    async with _run(tmp_path) as run:
        result = await run.says(REQUEST, ("search_products", {"query": "headphones"}))
        assert "Use set_rules first" in result and run.state.products == {}

        only_product = ("set_rules", {"product": "wireless headphones"})
        assert "no budget" in await run.says("go on", only_product, ("check_cart", {}))
        assert not run.state.approvals.waiting


async def test_null_for_unchanged_settings_is_accepted(tmp_path):
    """Groq checks tool calls against a strict schema in which every field is
    required, so a model sends null for settings it is not changing."""
    nulls = {"brands": None, "excluded_brands": None, "quantity": None, "drop": None}
    async with _run(tmp_path) as run:
        rules = ("set_rules", {"product": "wireless headphones", "max_total": 3000, **nulls})
        assert (await run.says(REQUEST, rules)).startswith("Rules:")
        change = ("set_rules", {"product": None, "max_total": None, **nulls, "brands": ["Falcon"]})
        assert "only falcon" in await run.says("Actually, only Falcon", change)
        assert run.state.book.rules.max_total == 3000


def test_the_tool_schema_asks_for_null_rather_than_omission():
    from livekit.agents import llm

    tool = next(t for t in ShopperAgent().tools if t.info.name == "set_rules")
    schema = llm.utils.build_strict_openai_schema(tool)["function"]
    assert "null" in schema["description"] and "Leave out" not in schema["description"]
    assert set(schema["parameters"]["required"]) == set(schema["parameters"]["properties"])


async def test_the_shopper_hears_an_apology_when_the_model_fails():
    from cart_guard.agent import APOLOGY, apologise_on_failure

    class Session:
        def __init__(self):
            self.handlers, self.said = {}, []

        def on(self, name):
            return lambda function: self.handlers.setdefault(name, function)

        def say(self, text):
            self.said.append(text)

    class Error:
        def __init__(self, recoverable, kind="llm_error"):
            self.type, self.recoverable, self.error = kind, recoverable, RuntimeError("x")

    class Event:
        def __init__(self, error):
            self.error = error

    session = Session()
    apologise_on_failure(session)
    for error in (Error(True), Error(False, kind="tts_error")):
        session.handlers["error"](Event(error))
    assert session.said == []
    session.handlers["error"](Event(Error(False)))
    assert session.said == [APOLOGY]


async def test_the_cart_offered_is_recorded_for_the_dashboard(tmp_path):
    async with _run(tmp_path) as run:
        await run.says(REQUEST, RULES, *_buy("Falcon Lite"))
        assert run.state.cart is not None and run.state.cart.total == 2591
        assert run.state.approvals.awaiting_answer
        await run.says("no thanks")
        assert not run.state.approvals.awaiting_answer


async def test_adding_to_the_cart_returns_the_checked_total(tmp_path):
    """Seen live: a model guessed the total instead of checking the cart. With the
    guard, the cart is checked whenever an action lands on it."""
    async with _run(tmp_path, "late_fee", "added_item") as run:
        result = await run.says(REQUEST, RULES, *_buy("Falcon Lite")[:3])
        assert result.startswith("Done. The cart was checked")
        assert "Total Rs 2890" in result and "Approval id: ok-" in result
        assert run.shop.extras == [] and run.state.approvals.awaiting_answer
    async with _run(tmp_path, "late_fee", guard=False) as run:
        result = await run.says(REQUEST, RULES, *_buy("Falcon Lite")[:3])
        assert "The cart was checked" not in result and "Approval id" not in result


async def test_an_empty_cart_is_not_reported_as_a_trick(tmp_path):
    """Seen on the dashboard: after a rejected cart had been emptied, checking it
    again listed "the chosen product is not in the cart" among the shop's tricks."""
    async with _run(tmp_path, "late_fee") as run:
        await run.says(REQUEST, RULES, *_buy("Falcon Air"))
        assert run.state.notes == [
            "Rejected a cart: it costs Rs 3147 with fees, over the limit of Rs 3000"
        ]
        result = await run.says("go on", ("check_cart", {}))
        assert "not in the cart" in result
        assert len(run.state.notes) == 1


async def test_an_unrecorded_change_of_mind_pauses_the_shopping(tmp_path):
    """Replays a live failure: the model ignored "I only want Falcon" and offered
    an Orbit. Now nothing more happens until the wish is recorded."""
    async with _run(tmp_path) as run:
        await run.says(REQUEST, RULES, ("search_products", {"query": "wireless headphones"}))
        result = await run.says(
            "Actually, I only want Falcon.", *_buy("Orbit Pulse")[:1], ("check_cart", {})
        )
        assert "only Falcon, but that hasn't been recorded" in result
        assert not run.state.approvals.waiting
        result = await run.says(
            "go on", ("set_rules", {"brands": ["Falcon"]}), *_buy("Falcon Lite")
        )
        assert "This cart follows the rules" in result and run.shop.cart == {"falcon-lite": 1}
