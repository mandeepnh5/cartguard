"""``python -m cart_guard console``, with clear messages when setup is incomplete."""

from __future__ import annotations

import json
import sys
import urllib.request
from typing import NoReturn

from dotenv import load_dotenv

from .config import Settings


def _fail(message: str) -> NoReturn:
    print(f"CartGuard: {message}", file=sys.stderr)
    raise SystemExit(1)


def check_setup(settings: Settings) -> None:
    """Stop early, and say how to fix it, if the model cannot be reached."""
    if settings.provider != "ollama":
        if not settings.api_key:
            name = settings.provider.upper()
            _fail(f"LLM_PROVIDER is {settings.provider}, but {name}_API_KEY in .env is empty.")
        return

    url = f"{settings.ollama_url.rstrip('/')}/models"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            models = {row["id"] for row in json.load(response)["data"] or []}
    except OSError as error:
        _fail(f"cannot reach Ollama at {url} ({error}).\n  Start the Ollama app and try again.")
    if not models & {settings.model, f"{settings.model}:latest"}:
        fix = r".\make model" if settings.model == "scout" else f"ollama pull {settings.model}"
        _fail(f"Ollama has no model '{settings.model}'. Run: {fix}")


def main() -> None:
    load_dotenv()
    try:
        settings = Settings.from_env()
    except ValueError as error:
        _fail(str(error))
    if "console" in sys.argv[1:2]:
        check_setup(settings)

    # Imported late so that a setup problem is reported at once.
    from livekit.agents import WorkerOptions, cli

    from .agent import entrypoint, prewarm

    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint, prewarm_fnc=prewarm))


if __name__ == "__main__":
    main()
