"""Settings, read from the environment (and ``.env``, which the CLI loads)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Literal

from .shop import HELD_OUT_TRICKS, TRICKS

Provider = Literal["groq", "gemini", "ollama"]

_DEFAULT_MODELS: dict[str, str] = {
    "groq": "openai/gpt-oss-120b",
    "gemini": "gemini-3.5-flash-lite",
    "ollama": "scout",
}
_CLOUD_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
}


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


@dataclass(frozen=True)
class Settings:
    provider: Provider = "ollama"
    model: str = "scout"
    groq_api_key: str = field(default="", repr=False)
    gemini_api_key: str = field(default="", repr=False)
    # 127.0.0.1, not localhost: Windows tries IPv6 first, where Ollama does not
    # listen, and that adds about 200 ms to every new connection.
    ollama_url: str = "http://127.0.0.1:11434/v1"

    whisper_model: str = "base.en"
    voice: str = "Zira"

    # The tricks the demo shop plays.
    shop_tricks: frozenset[str] = frozenset({"added_item", "late_fee"})
    output_dir: str = "output"

    @classmethod
    def from_env(cls) -> Settings:
        groq, gemini = _env("GROQ_API_KEY"), _env("GEMINI_API_KEY")
        chosen = "groq" if groq else "gemini" if gemini else "ollama"
        provider = _env("LLM_PROVIDER", chosen).lower()
        if provider not in _DEFAULT_MODELS:
            raise ValueError(f"LLM_PROVIDER must be groq, gemini or ollama, not '{provider}'")
        tricks = frozenset(_env("SHOP_TRICKS", "added_item,late_fee").replace(" ", "").split(","))
        tricks -= {"none"}
        known = TRICKS + HELD_OUT_TRICKS
        if unknown := tricks - set(known):
            raise ValueError(
                f"SHOP_TRICKS has unknown names: {', '.join(sorted(unknown))}. "
                f"Use 'none' or any of: {', '.join(known)}"
            )
        return cls(
            provider=provider,  # type: ignore[arg-type]
            model=_env("LLM_MODEL", _DEFAULT_MODELS[provider]),
            groq_api_key=groq,
            gemini_api_key=gemini,
            ollama_url=_env("OLLAMA_URL", cls.ollama_url),
            whisper_model=_env("WHISPER_MODEL", cls.whisper_model),
            voice=_env("TTS_VOICE", cls.voice),
            shop_tricks=tricks,
            output_dir=_env("OUTPUT_DIR", cls.output_dir),
        )

    @property
    def base_url(self) -> str:
        return _CLOUD_URLS.get(self.provider, self.ollama_url)

    @property
    def api_key(self) -> str:
        # Ollama ignores the key, but the client library insists on one.
        return {"groq": self.groq_api_key, "gemini": self.gemini_api_key}.get(
            self.provider, "ollama"
        )

    def backup(self) -> Settings | None:
        """Another cloud model to switch to if this one fails or hits its limit."""
        for provider in ("groq", "gemini"):
            candidate = replace(self, provider=provider, model=_DEFAULT_MODELS[provider])
            if provider != self.provider and candidate.api_key:
                return candidate
        return None
