"""Builds the language model, the same way for the app and the evals."""

from __future__ import annotations

from typing import Any

from livekit.agents import APIConnectOptions
from livekit.agents.voice.agent_session import SessionConnectOptions
from livekit.plugins import openai

from .config import Settings

# Rules, search, open, add, answer an offer, remove, check, and one retry of
# most of those. LiveKit's default of 3 would cut a normal request short.
MAX_TOOL_STEPS = 14

_TIMEOUT = 90.0

# LiveKit gives up on a model request after 10 seconds by default, whatever
# timeout the model itself was given. Ollama can need longer to load a model.
CONNECTION = SessionConnectOptions(llm_conn_options=APIConnectOptions(timeout=_TIMEOUT))


def build_llm(settings: Settings) -> Any:
    options: dict[str, Any] = {}
    if "gpt-oss" in settings.model:
        # Reasoning tokens count towards Groq's free limit and delay the reply.
        options["reasoning_effort"] = "low"
    return openai.LLM(
        model=settings.model,
        base_url=settings.base_url,
        api_key=settings.api_key,
        # One browser, so one step at a time.
        parallel_tool_calls=False,
        temperature=0.0,
        timeout=_TIMEOUT,
        # Retries wait as long as the provider asks, which rides out rate limits.
        max_retries=6,
        **options,
    )
