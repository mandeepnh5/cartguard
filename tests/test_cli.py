"""The startup check stops early, with a fix, when something is missing."""

from __future__ import annotations

import pytest

from cart_guard import __main__ as cli
from cart_guard.config import Settings


@pytest.fixture(autouse=True)
def _edge_and_zira(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_edge_installed", lambda: True)
    monkeypatch.setattr("cart_guard.speech.installed_voices", lambda: ["Microsoft Zira"])


def _fails(settings: Settings, capsys) -> str:
    with pytest.raises(SystemExit):
        cli.check_setup(settings)
    return capsys.readouterr().err


def test_a_ready_cloud_setup_passes():
    cli.check_setup(Settings(provider="groq", model="m", groq_api_key="k"))


def test_a_missing_key_is_explained(capsys):
    assert "GROQ_API_KEY" in _fails(Settings(provider="groq", model="m"), capsys)


def test_missing_edge_is_explained(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_edge_installed", lambda: False)
    settings = Settings(provider="groq", model="m", groq_api_key="k")
    assert "Microsoft Edge" in _fails(settings, capsys)


def test_a_voice_windows_does_not_have_is_explained(capsys):
    settings = Settings(provider="groq", model="m", groq_api_key="k", voice="Nobody")
    message = _fails(settings, capsys)
    assert "Nobody" in message and "Microsoft Zira" in message


def test_an_unreachable_ollama_is_explained(capsys):
    settings = Settings(provider="ollama", ollama_url="http://127.0.0.1:9/v1")
    assert "cannot reach Ollama" in _fails(settings, capsys)


def test_the_real_checks_find_edge_and_a_voice(monkeypatch):
    """Not mocked: Edge and at least one voice on this PC."""
    monkeypatch.undo()
    from cart_guard.speech import installed_voices

    assert cli._edge_installed()
    if not installed_voices():
        # Windows Server images, such as CI runners, can come without voices.
        pytest.skip("this Windows has no speech voices installed")
