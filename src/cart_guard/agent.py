"""Runs one voice session: speech in, the agent, speech out, the browser and the
dashboard."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from livekit.agents import (
    AgentSession,
    ErrorEvent,
    JobContext,
    JobProcess,
    TurnHandlingOptions,
    llm,
)

# Plugins must be imported on the main thread, and this module is. The session
# itself runs on another one, where importing them would fail.
from livekit.plugins import silero

from .browser import ShopBrowser
from .config import Settings
from .dashboard import Dashboard
from .llm import CONNECTION, MAX_TOOL_STEPS, build_llm
from .metrics import CallMetrics
from .shop import Shop
from .shopper import GREETING, ShopperAgent, ShopState
from .speech import WhisperSTT, WindowsTTS, load_whisper
from .transcript import CallTranscript

logger = logging.getLogger("cart_guard")

APOLOGY = "Sorry, something went wrong on my side. Please say that again."


def language_model(settings: Settings, *, ollama_ready: bool = False):
    """The chosen model, with backups behind it: the other cloud service if it
    has a key, then Ollama on this PC if it's running.

    The evals never do this: a run that switched models halfway would mix two
    models' results in one table.
    """
    chain = [settings, *settings.backups(ollama_ready=ollama_ready)]
    models = [build_llm(each) for each in chain]
    if len(models) == 1:
        return models[0]
    # LiveKit's default of 5 s per attempt is shorter than some replies with
    # tools take, and Ollama may first have to load its model.
    return llm.FallbackAdapter(models, attempt_timeout=30.0)


def build_session(
    settings: Settings, state: ShopState, *, vad=None, ollama_ready: bool = False
) -> AgentSession[ShopState]:
    return AgentSession[ShopState](
        stt=WhisperSTT(model=settings.whisper_model, language="en"),
        llm=language_model(settings, ollama_ready=ollama_ready),
        tts=WindowsTTS(voice=settings.voice),
        vad=vad or silero.VAD.load(),
        turn_handling=TurnHandlingOptions(turn_detection="vad"),
        userdata=state,
        max_tool_steps=MAX_TOOL_STEPS,
        conn_options=CONNECTION,
    )


def apologise_on_failure(session: Any) -> None:
    """Speak up when the model fails for good, rather than leave the shopper waiting.

    LiveKit has used up its retries (and any backup model) by the time it
    reports an error as unrecoverable.
    """

    @session.on("error")
    def _on_error(event: ErrorEvent) -> None:
        if event.error.type == "llm_error" and not event.error.recoverable:
            logger.error("the model failed: %s", event.error.error)
            session.say(APOLOGY)


def prewarm(proc: JobProcess) -> None:
    """Load the speech models before the first words, not during them."""
    proc.userdata["vad"] = silero.VAD.load()
    load_whisper(Settings.from_env().whisper_model)


async def entrypoint(ctx: JobContext) -> None:
    settings = Settings.from_env()
    output = Path(settings.output_dir)
    call_id = time.strftime("%Y%m%d-%H%M%S")
    metrics = CallMetrics(call_id=call_id, metrics_dir=output / "metrics")
    transcript = CallTranscript(call_id=call_id, transcript_dir=output / "transcripts")

    resources = AsyncExitStack()

    async def _finish(_reason: str = "") -> None:
        metrics.finalize()
        transcript.finalize()
        await resources.aclose()

    ctx.add_shutdown_callback(_finish)

    shop = await resources.enter_async_context(Shop(tricks=settings.shop_tricks))
    browser = await resources.enter_async_context(ShopBrowser(shop.url))
    state = ShopState(
        browser=browser,
        receipts_dir=output / "receipts",
        typed_approvals_only=not settings.voice_approvals,
    )
    ollama_ready = (
        settings.provider != "ollama"
        and (await asyncio.to_thread(settings.ollama_problem, timeout=2.0)) is None
    )
    session = build_session(
        settings, state, vad=ctx.proc.userdata.get("vad"), ollama_ready=ollama_ready
    )
    dashboard = await resources.enter_async_context(
        Dashboard(session, state, model=settings.model, tricks=settings.shop_tricks)
    )
    for listener in (state, metrics, transcript, dashboard):
        listener.attach(session)
    apologise_on_failure(session)

    await ctx.connect()
    await session.start(agent=ShopperAgent(), room=ctx.room)
    print(f"\nCartGuard dashboard: {dashboard.url}\n", flush=True)
    if os.getenv("CARTGUARD_NO_DASHBOARD_WINDOW") != "1":
        # The default browser, not the shop's contained window, which can't reach it.
        os.startfile(dashboard.url)  # noqa: S606 - a local URL the app itself created
    await session.say(GREETING, allow_interruptions=True)
