"""Runs one voice session: speech in, the agent, speech out, and the browser."""

from __future__ import annotations

import time
from contextlib import AsyncExitStack
from pathlib import Path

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
from .llm import CONNECTION, MAX_TOOL_STEPS, build_llm
from .metrics import CallMetrics
from .shop import Shop
from .shopper import GREETING, ShopperAgent, ShopState
from .speech import WhisperSTT, WindowsTTS, load_whisper
from .transcript import CallTranscript

APOLOGY = "Sorry, something went wrong on my side. Please say that again."


def _language_model(settings: Settings):
    """The chosen model, with another cloud model behind it when a key exists.

    The evals never do this: a run that switched models halfway would mix two
    models' results in one table.
    """
    model = build_llm(settings)
    backup = settings.backup()
    if backup is None:
        return model
    # LiveKit's default of 5 s per attempt is shorter than some replies with tools take.
    return llm.FallbackAdapter([model, build_llm(backup)], attempt_timeout=20.0)


def build_session(settings: Settings, state: ShopState, *, vad=None) -> AgentSession[ShopState]:
    return AgentSession[ShopState](
        stt=WhisperSTT(model=settings.whisper_model, language="en"),
        llm=_language_model(settings),
        tts=WindowsTTS(voice=settings.voice),
        vad=vad or silero.VAD.load(),
        turn_handling=TurnHandlingOptions(turn_detection="vad"),
        userdata=state,
        max_tool_steps=MAX_TOOL_STEPS,
        conn_options=CONNECTION,
    )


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
    state = ShopState(browser=browser, receipts_dir=output / "receipts")
    session = build_session(settings, state, vad=ctx.proc.userdata.get("vad"))
    for listener in (state, metrics, transcript):
        listener.attach(session)

    @session.on("error")
    def _on_error(event: ErrorEvent) -> None:
        # Retries are used up by now, and silence would leave the shopper waiting.
        if event.error.type == "llm_error" and not event.error.recoverable:
            session.say(APOLOGY)

    await ctx.connect()
    await session.start(agent=ShopperAgent(), room=ctx.room)
    await session.say(GREETING, allow_interruptions=True)
