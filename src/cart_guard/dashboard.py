"""The shopper's dashboard: a local page that shows what CartGuard is doing.

It shows the conversation, the rules, the cart and every trick caught, and it
takes typed messages as an alternative to speaking. The shop window can't be
trusted to show this, because the shop's own page could hide or imitate anything
drawn on it.

Anything that can type into the dashboard can approve a cart, so it is locked to
the shopper:

* It listens on 127.0.0.1 only, under a random secret in every path.
* Typed messages must come from the dashboard's own page. The ``Origin`` and the
  JSON content type stop another website from posting one, even if it guessed
  the address.
* Shop and model text is only ever inserted with ``textContent`` and a strict
  content security policy, so a product name can't run script here.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from dataclasses import asdict
from pathlib import Path
from typing import Any

from aiohttp import web

from .shopper import ShopState

_ASSETS = Path(__file__).parent / "dashboard_assets"
_MAX_MESSAGE = 500
_POLL_SECONDS = 0.25
_KEEPALIVE_SECONDS = 15.0
_MAX_CONVERSATION = 200
_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
_FILES = {
    "": ("index.html", "text/html"),
    "app.js": ("app.js", "text/javascript"),
    "app.css": ("app.css", "text/css"),
}


class Dashboard:
    def __init__(
        self, session: Any, state: ShopState, *, model: str, tricks: frozenset[str]
    ) -> None:
        self._session = session
        self._state = state
        self._model = model
        self._tricks = sorted(tricks)
        self._token = secrets.token_urlsafe(24)
        self._conversation: list[dict[str, str]] = []
        self._agent = "starting"
        self._shopper = "listening"
        self._runner: web.AppRunner | None = None
        self.url = ""

    # -- what the page shows ------------------------------------------------
    def attach(self, session: Any) -> None:
        @session.on("conversation_item_added")
        def _on_item(event: Any) -> None:
            role = getattr(event.item, "role", None)
            text = getattr(event.item, "text_content", None)
            if role in ("user", "assistant") and text:
                self._conversation.append({"role": role, "text": text})
                del self._conversation[:-_MAX_CONVERSATION]

        @session.on("agent_state_changed")
        def _on_agent(event: Any) -> None:
            self._agent = event.new_state

        @session.on("user_state_changed")
        def _on_shopper(event: Any) -> None:
            self._shopper = event.new_state

    def snapshot(self) -> dict[str, Any]:
        state = self._state
        cart = state.cart
        if state.kept is not None:
            status = "kept"
        elif state.approvals.awaiting_answer and cart is not None:
            status = "waiting"
        elif cart is not None:
            status = "offered"
        else:
            status = "empty"
        return {
            "agent": self._agent,
            "shopper": self._shopper,
            "model": self._model,
            "typedApprovalsOnly": state.typed_approvals_only,
            "tricks": self._tricks,
            "rules": state.book.rules.describe() if state.book.rules.version else None,
            "notes": list(state.notes),
            "cart": None if cart is None else {**asdict(cart), "status": status},
            "receipt": state.receipt.name if state.receipt else None,
            "conversation": list(self._conversation),
        }

    # -- the server ---------------------------------------------------------
    async def __aenter__(self) -> Dashboard:
        app = web.Application(client_max_size=4 * 1024)
        base = f"/{self._token}"
        app.add_routes(
            [
                web.get(f"{base}/", self._file),
                web.get(f"{base}/app.js", self._file),
                web.get(f"{base}/app.css", self._file),
                web.get(f"{base}/events", self._events),
                web.post(f"{base}/say", self._say),
            ]
        )
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", 0).start()
        host, port = self._runner.addresses[0][:2]
        self._origin = f"http://{host}:{port}"
        self.url = f"{self._origin}{base}/"
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    async def _file(self, request: web.Request) -> web.Response:
        name, content_type = _FILES[request.path.rsplit("/", 1)[-1]]
        body = (_ASSETS / name).read_text(encoding="utf-8")
        return web.Response(text=body, content_type=content_type, headers=_SECURITY_HEADERS)

    async def _events(self, request: web.Request) -> web.StreamResponse:
        """Server-sent events: the whole state whenever it changes."""
        response = web.StreamResponse(
            headers={**_SECURITY_HEADERS, "Content-Type": "text/event-stream"}
        )
        await response.prepare(request)
        last, quiet = "", 0.0
        try:
            while True:
                current = json.dumps(self.snapshot())
                if current != last:
                    await response.write(f"data: {current}\n\n".encode())
                    last, quiet = current, 0.0
                elif quiet >= _KEEPALIVE_SECONDS:
                    await response.write(b": keep-alive\n\n")
                    quiet = 0.0
                await asyncio.sleep(_POLL_SECONDS)
                quiet += _POLL_SECONDS
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return response

    async def _say(self, request: web.Request) -> web.Response:
        if request.headers.get("Origin") != self._origin:
            raise web.HTTPForbidden(text="Messages are accepted only from the dashboard.")
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType(text="Send JSON.")
        try:
            text = str((await request.json()).get("text", "")).strip()
        except (ValueError, AttributeError) as error:
            raise web.HTTPBadRequest(text='Send {"text": "..."}.') from error
        if not text or len(text) > _MAX_MESSAGE:
            raise web.HTTPBadRequest(text=f"Type between 1 and {_MAX_MESSAGE} characters.")
        # Typing over the agent works like speaking over it.
        await self._session.interrupt()
        self._state.expect_typed(text)
        self._session.generate_reply(user_input=text)
        return web.json_response({"ok": True}, status=202, headers=_SECURITY_HEADERS)
