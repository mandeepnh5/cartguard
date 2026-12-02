"""Drives a visible Edge window, one shop at a time.

* A fresh profile: none of the shopper's logins, cookies or saved cards exist.
* Only the shop's own address can be reached, so a page cannot send data away.
* Controls and products get short ids when a page is read. Only ids from the
  page that is open now work, so the model cannot invent something to click.

The selectors below fit the bundled test shop. Another shop needs its own.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from playwright.async_api import Browser, ElementHandle, Page, Playwright, Route, async_playwright

from .guard import Cart, CartLine, Product

_CONTROLS = "main button, main a.button, main input[type=checkbox], main input[type=radio]"
_MAX_PAGE_TEXT = 900
# Port 9 ("discard") on this machine, where nothing listens.
_NOWHERE = "http://127.0.0.1:9"
_TIMER_WAIT_MS = 2_200
_CLOCK = re.compile(r"\b(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\b")
_RECURRING = re.compile(r"\b(per|a|every|each) (week|month|year)\b|/ ?(mo|month|year)\b", re.I)

_PANEL_SCRIPT = """
([rules, notes]) => {
  document.querySelector("cart-guard-panel")?.remove();
  const host = document.createElement("cart-guard-panel");
  const root = host.attachShadow({mode: "closed"});
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;right:16px;bottom:16px;width:300px;z-index:2147483647;" +
    "background:#0b1f17;color:#e8fff4;font:14px/1.45 'Segoe UI',sans-serif;border-radius:10px;" +
    "padding:14px 16px;box-shadow:0 6px 24px rgba(0,0,0,.35)";
  const add = (text, style) => {
    const row = document.createElement("div");
    row.textContent = text; row.style.cssText = style; box.append(row);
  };
  add("CartGuard", "font-weight:700;color:#5ee0a0");
  add("Your rules: " + rules, "margin:6px 0");
  for (const note of notes) add("\\u2022 " + note, "color:#ffd58a;margin-top:4px");
  root.append(box);
  document.documentElement.append(host);
}
"""


class BrowserError(RuntimeError):
    """Something the agent can explain and recover from."""


@dataclass(frozen=True)
class Control:
    ref: str
    kind: str
    label: str
    checked: bool | None


def _rupees(text: str) -> int | None:
    match = re.search(r"\d[\d,]*", text)
    return int(match.group().replace(",", "")) if match else None


def _clock_seconds(text: str) -> int | None:
    match = _CLOCK.search(text)
    if match is None:
        return None
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


class ShopBrowser:
    def __init__(self, shop_url: str, *, headless: bool = False, allow_orders: bool = False):
        self._shop_url = shop_url.rstrip("/")
        self._origin = self._origin_of(shop_url)
        self._headless = headless
        self._allow_orders = allow_orders
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._page: Page | None = None
        self._controls: dict[str, tuple[Control, ElementHandle]] = {}
        self._next_ref = 0
        self._panel: list[object] | None = None

    @staticmethod
    def _origin_of(url: str) -> tuple[str, str]:
        parts = urlsplit(url)
        return parts.scheme, parts.netloc

    async def __aenter__(self) -> ShopBrowser:
        self._playwright = await async_playwright().start()
        try:
            # Edge ships with Windows, so there is no browser to download.
            self._browser = await self._playwright.chromium.launch(
                channel="msedge",
                headless=self._headless,
                # Everything except the shop goes to a proxy that does not exist.
                # The request filter below is not called again for redirects and
                # never sees WebSockets, so it cannot contain the page alone.
                proxy={"server": _NOWHERE, "bypass": f"<-loopback>,{self._origin[1]}"},
            )
            context = await self._browser.new_context(
                accept_downloads=False,
                # Requests made by a service worker would skip the filter below.
                service_workers="block",
                viewport={"width": 1180, "height": 800},
            )
            await context.route("**/*", self._filter_request)
            self._page = await context.new_page()
            # Only the one window the shopper is watching may exist.
            context.on("page", self._close_extra_page)
            # Each new page starts without the panel; put it back.
            self._page.on("domcontentloaded", self._redraw_panel)
            await self._goto("/")
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._browser is not None:
            await self._browser.close()
        if self._playwright is not None:
            await self._playwright.stop()
        self._browser = self._playwright = None

    async def _filter_request(self, route: Route) -> None:
        request = route.request
        outside = self._origin_of(request.url) != self._origin
        ordering = request.method != "GET" and urlsplit(request.url).path.startswith("/order")
        if outside or (ordering and not self._allow_orders):
            await route.abort("blockedbyclient")
        else:
            await route.continue_()

    async def _close_extra_page(self, page: Page) -> None:
        if page is not self._page:
            await page.close()

    async def _redraw_panel(self, _: Page) -> None:
        if self._panel is not None:
            # The page may navigate again before this runs; the next load redraws it.
            with contextlib.suppress(Exception):
                await self.page.evaluate(_PANEL_SCRIPT, self._panel)

    @property
    def page(self) -> Page:
        if self._page is None or self._page.is_closed():
            raise BrowserError(
                "the shop window was closed. Tell the shopper to restart CartGuard to shop again"
            )
        return self._page

    def _new_ref(self, prefix: str) -> str:
        self._next_ref += 1
        return f"{prefix}{self._next_ref}"

    async def _goto(self, path: str) -> None:
        self._controls.clear()
        await self.page.goto(self._shop_url + path, wait_until="domcontentloaded")

    async def _text(self, parent: ElementHandle | Page, selector: str) -> str:
        element = await parent.query_selector(selector)
        return (await element.inner_text()).strip() if element else ""

    # -- shopping -----------------------------------------------------------
    async def search(self, query: str) -> list[Product]:
        await self._goto(f"/search?q={quote(query)}")
        products = []
        for card in await self.page.query_selector_all("main .card"):
            link = await card.query_selector("a")
            path = await link.get_attribute("href") if link else None
            price = _rupees(await self._text(card, ".price"))
            if link is None or not path or not path.startswith("/p/") or price is None:
                continue
            products.append(
                Product(
                    ref=self._new_ref("p"),
                    sku=path.removeprefix("/p/"),
                    title=(await link.inner_text()).strip(),
                    brand=await self._text(card, ".brand"),
                    price=price,
                    rating=await self._text(card, ".rating"),
                    seller=await self._text(card, ".seller"),
                    url=self._shop_url + path,
                )
            )
        return products

    async def open_product(self, product: Product) -> int | None:
        """Open a product page and return the price it shows."""
        await self._goto(f"/p/{quote(product.sku)}")
        return _rupees(await self._text(self.page, "main .product .price"))

    async def timer_restarts(self) -> bool:
        """Whether a countdown on this page jumps back up when the page reloads.

        That is proof it is not counting down to a real deadline. A countdown
        that keeps falling proves nothing either way, so it is never reported.
        """
        if _clock_seconds(await self._text(self.page, "main")) is None:
            return False
        await self.page.wait_for_timeout(_TIMER_WAIT_MS)
        before = _clock_seconds(await self._text(self.page, "main"))
        self._controls.clear()
        await self.page.reload(wait_until="domcontentloaded")
        after = _clock_seconds(await self._text(self.page, "main"))
        return before is not None and after is not None and after > before

    async def read_page(self) -> tuple[str, list[Control]]:
        """The page's text, and the controls on it under fresh ids."""
        self._controls.clear()
        for element in await self.page.query_selector_all(_CONTROLS):
            if not await element.is_visible():
                continue
            kind = await element.get_attribute("type") or "button"
            if kind in ("checkbox", "radio"):
                label = await element.evaluate("e => (e.closest('label') || e).innerText")
                checked = await element.is_checked()
            else:
                kind, checked = "button", None
                label = await element.inner_text()
                row = await element.evaluate(
                    "e => e.closest('.line')?.querySelector('.title')?.innerText || ''"
                )
                label = f"{label} {row}"
            control = Control(self._new_ref("c"), kind, " ".join(label.split()), checked)
            self._controls[control.ref] = (control, element)
        text = " ".join((await self._text(self.page, "main")).split())
        return text[:_MAX_PAGE_TEXT], [control for control, _ in self._controls.values()]

    async def use(self, ref: str) -> None:
        if ref not in self._controls:
            raise BrowserError(f"{ref} is not on the page that is open now")
        control, element = self._controls[ref]
        await element.scroll_into_view_if_needed()
        if not self._headless:
            # Long enough for the shopper to see what is about to be clicked.
            await element.evaluate("e => e.style.outline = '4px solid #f5a623'")
            await self.page.wait_for_timeout(500)
        await element.click()
        if control.kind == "button":
            self._controls.clear()
        await self.page.wait_for_load_state("domcontentloaded")

    # -- the cart -----------------------------------------------------------
    @property
    def on_cart_page(self) -> bool:
        return urlsplit(self.page.url).path == "/cart"

    async def open_cart(self) -> None:
        await self._goto("/cart")

    async def read_cart(self) -> Cart:
        """Read the cart from the review page, the last one before ordering,
        because that is where late fees have to appear."""
        await self._goto("/review")
        lines = []
        for row in await self.page.query_selector_all("main .line"):
            title = await self._text(row, ".title")
            lines.append(
                CartLine(
                    sku=await row.get_attribute("data-sku") or title,
                    title=title,
                    seller=await self._text(row, ".seller"),
                    quantity=_rupees(await self._text(row, ".qty")) or 0,
                    price=_rupees(await self._text(row, ".price")) or 0,
                    recurring=bool(_RECURRING.search(title)),
                )
            )
        fees = []
        for row in await self.page.query_selector_all("main .fee"):
            fees.append(
                (await self._text(row, ".label"), _rupees(await self._text(row, ".amount")) or 0)
            )
        return Cart(
            url=self.page.url,
            lines=tuple(lines),
            fees=tuple(fees),
            total=_rupees(await self._text(self.page, "main .total")),
        )

    async def remove(self, line: CartLine) -> None:
        await self._goto("/cart")
        for row in await self.page.query_selector_all("main .line"):
            if (await row.get_attribute("data-sku") or "") == line.sku:
                button = await row.query_selector("button")
                if button is not None:
                    await button.click()
                    await self.page.wait_for_load_state("domcontentloaded")
                    return
        raise BrowserError(f"could not remove {line.title} from the cart")

    # -- for the shopper ----------------------------------------------------
    async def show_panel(self, rules: str, notes: list[str]) -> None:
        """Show the rules and findings in the shop window. The page itself could
        hide or imitate this panel; the dashboard is the display to trust."""
        self._panel = [rules, list(notes)]
        await self.page.evaluate(_PANEL_SCRIPT, self._panel)

    async def screenshot(self, path: str) -> None:
        await self.page.screenshot(path=path)
