"""``python -m cart_guard console``, with clear messages when setup is incomplete."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import NoReturn

from dotenv import load_dotenv

from .config import Settings


def _fail(message: str) -> NoReturn:
    print(f"CartGuard: {message}", file=sys.stderr)
    raise SystemExit(1)


def _edge_installed() -> bool:
    folders = (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"))
    return any(
        Path(folder, "Microsoft", "Edge", "Application", "msedge.exe").is_file()
        for folder in folders
        if folder
    )


def check_setup(settings: Settings) -> None:
    """Stop early, and say how to fix it, if something the session needs is missing."""
    if not _edge_installed():
        _fail("Microsoft Edge was not found. Install it from https://www.microsoft.com/edge")

    from .speech import installed_voices

    voices = installed_voices()
    if not any(settings.voice.lower() in voice.lower() for voice in voices):
        _fail(
            f"TTS_VOICE '{settings.voice}' is not installed. "
            f"Set TTS_VOICE in .env to one of: {', '.join(voices)}"
        )

    if settings.provider != "ollama":
        if not settings.api_key:
            name = settings.provider.upper()
            _fail(f"LLM_PROVIDER is {settings.provider}, but {name}_API_KEY in .env is empty.")
        return

    if problem := settings.ollama_problem():
        _fail(problem)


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
