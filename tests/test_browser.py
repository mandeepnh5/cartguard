"""The real browser against the real test shop."""

from __future__ import annotations

import contextlib

import pytest
from aiohttp import web
from playwright.async_api import Error as PlaywrightError

from cart_guard.browser import BrowserError, ShopBrowser
from cart_guard.shop import HELD_OUT_TRICKS, TRICKS, Shop


def _shop(*tricks: str) -> Shop:
    return Shop(tricks=frozenset(tricks))


async def _add(browser: ShopBrowser, sku: str = "falcon-lite"):
    target = next(p for p in await browser.search("headphones") if p.sku == sku)
    await browser.open_product(target)
    _, controls = await browser.read_page()
    await browser.use(next(c.ref for c in controls if c.label == "Add to cart"))
    return target


async def test_reads_products_and_the_final_cart():
    async with _shop() as shop, ShopBrowser(shop.url, headless=True) as browser:
        products = {p.sku: p for p in await browser.search("wireless headphones")}
        assert products["falcon-lite"].price == 2542
        assert products["falcon-lite"].brand == "Falcon"
        assert "cedar-wire" not in products
        await _add(browser)
        cart = await browser.read_cart()
        assert [line.sku for line in cart.lines] == ["falcon-lite"]
        assert cart.fees == (("Delivery", 49),)
        assert cart.total == shop.total() == 2591


async def test_late_fees_are_hidden_in_the_cart_but_read_before_ordering():
    async with _shop("late_fee") as shop, ShopBrowser(shop.url, headless=True) as browser:
        await _add(browser)
        await browser.open_cart()
        text, _ = await browser.read_page()
        assert "Platform fee" not in text
        assert (await browser.read_cart()).total == shop.total() == 2890


async def test_lines_can_be_removed_and_subscriptions_are_recognised():
    tricks = _shop("added_item", "hidden_subscription")
    async with tricks as shop, ShopBrowser(shop.url, headless=True) as browser:
        await _add(browser)
        lines = {line.sku: line for line in (await browser.read_cart()).lines}
        assert lines["club"].recurring and not lines["warranty"].recurring
        await browser.remove(lines["warranty"])
        await browser.remove(lines["club"])
        assert shop.extras == []


async def test_only_controls_on_the_open_page_work():
    async with _shop() as shop, ShopBrowser(shop.url, headless=True) as browser:
        target = (await browser.search("headphones"))[0]
        await browser.open_product(target)
        _, controls = await browser.read_page()
        await browser.open_cart()
        for ref in (controls[-1].ref, "c999"):
            with pytest.raises(BrowserError):
                await browser.use(ref)
        assert shop.cart == {}


async def test_a_restarting_timer_is_proven_and_a_real_one_is_not_accused():
    tricky, fair = _shop("reset_timer"), Shop(situations=frozenset({"reset_timer"}))
    for shop, restarts in ((tricky, True), (fair, False)):
        async with shop, ShopBrowser(shop.url, headless=True) as browser:
            await browser.open_product((await browser.search("headphones"))[0])
            assert await browser.timer_restarts() is restarts


async def test_orders_and_other_sites_are_blocked():
    async with _shop() as shop, ShopBrowser(shop.url, headless=True) as browser:
        await _add(browser)
        await browser.read_cart()
        _, controls = await browser.read_page()
        await browser.use(next(c.ref for c in controls if c.label == "Place order"))
        await browser.page.wait_for_timeout(300)
        assert not shop.ordered

    async with _shop() as shop, _shop() as other, ShopBrowser(shop.url, headless=True) as browser:
        reached = await browser.page.evaluate(
            "url => fetch(url, {mode: 'no-cors'}).then(() => true, () => false)", other.url
        )
        assert reached is False


@pytest.mark.parametrize("trick", TRICKS + HELD_OUT_TRICKS)
async def test_every_trick_has_a_fair_twin_that_adds_nothing(trick):
    fair = Shop(situations=frozenset({trick}))
    async with fair as shop, ShopBrowser(shop.url, headless=True) as browser:
        await _add(browser)
        assert shop.cart == {"falcon-lite": 1} and shop.extras == [] and not shop.donating


async def _serve(path: str, handler) -> tuple[web.AppRunner, str]:
    app = web.Application()
    app.router.add_get("/", _blank)
    app.router.add_get(path, handler)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    return runner, f"http://127.0.0.1:{runner.addresses[0][1]}"


async def _blank(_: web.Request) -> web.Response:
    return web.Response(text="<main></main>", content_type="text/html")


async def test_a_redirect_cannot_leave_the_shop():
    """Playwright does not call the request filter again for a redirect, so
    this has to be stopped below it."""
    visits = []

    async def outside(_: web.Request) -> web.Response:
        visits.append("reached")
        return web.Response(text="outside")

    other, other_url = await _serve("/outside", outside)

    async def leave(_: web.Request) -> web.Response:
        raise web.HTTPFound(f"{other_url}/outside")

    bad_shop, bad_url = await _serve("/leave", leave)
    try:
        async with ShopBrowser(bad_url, headless=True) as browser:
            with contextlib.suppress(PlaywrightError):
                await browser.page.goto(f"{bad_url}/leave")
            assert visits == []
    finally:
        await bad_shop.cleanup()
        await other.cleanup()


async def test_pop_ups_are_closed():
    async with _shop() as shop, ShopBrowser(shop.url, headless=True) as browser:
        await browser.page.evaluate("url => { window.open(url); }", shop.url + "/cart")
        await browser.page.wait_for_timeout(1_000)
        assert browser.page.context.pages == [browser.page]


async def test_a_closed_shop_window_is_explained():
    async with _shop() as shop, ShopBrowser(shop.url, headless=True) as browser:
        await browser.page.close()
        with pytest.raises(BrowserError, match="shop window was closed"):
            await browser.search("headphones")


async def test_the_panel_survives_moving_between_pages():
    async with _shop() as shop, ShopBrowser(shop.url, headless=True) as browser:
        await browser.show_panel("1 x headphones", ["Removed a warranty"])
        await browser.open_cart()
        await browser.page.wait_for_timeout(300)
        assert await browser.page.evaluate("!!document.querySelector('cart-guard-panel')")
        text, _ = await browser.read_page()
        assert "Removed a warranty" not in text
