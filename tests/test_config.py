"""Choosing a model, and its backups, from what is in .env."""

from __future__ import annotations

import pytest

from cart_guard.config import Settings


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch):
    for name in (
        "GROQ_API_KEY",
        "GEMINI_API_KEY",
        "LLM_PROVIDER",
        "LLM_MODEL",
        "SHOP_TRICKS",
        "VOICE_APPROVALS",
    ):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch.setenv


def _chain(settings: Settings, *, ollama_ready: bool) -> list[str]:
    return [b.provider for b in settings.backups(ollama_ready=ollama_ready)]


@pytest.mark.parametrize(
    ("keys", "provider", "backups"),
    [
        ({"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, "gemini", ["groq", "ollama"]),
        ({"GEMINI_API_KEY": "m"}, "gemini", ["ollama"]),
        ({"GROQ_API_KEY": "g"}, "groq", ["ollama"]),
        ({}, "ollama", []),
    ],
)
def test_the_first_service_with_a_key_is_used_then_the_others(env, keys, provider, backups):
    for name, value in keys.items():
        env(name, value)
    settings = Settings.from_env()
    assert settings.provider == provider
    assert _chain(settings, ollama_ready=True) == backups
    assert _chain(settings, ollama_ready=False) == [b for b in backups if b != "ollama"]


def test_each_backup_uses_its_own_key_url_and_model(env):
    env("GROQ_API_KEY", "g")
    env("GEMINI_API_KEY", "m")
    env("LLM_PROVIDER", "groq")
    env("LLM_MODEL", "openai/gpt-oss-20b")
    gemini, ollama = Settings.from_env().backups(ollama_ready=True)
    assert (gemini.api_key, gemini.model) == ("m", "gemini-3.5-flash-lite")
    assert "googleapis.com" in gemini.base_url
    assert (ollama.api_key, ollama.model) == ("ollama", "scout")
    assert ollama.base_url.startswith("http://127.0.0.1")


@pytest.mark.parametrize(("value", "allowed"), [(None, True), ("on", True), ("off", False)])
def test_voice_approvals_can_be_turned_off(env, value, allowed):
    if value:
        env("VOICE_APPROVALS", value)
    assert Settings.from_env().voice_approvals is allowed


def test_mistakes_in_settings_are_explained(env):
    env("LLM_PROVIDER", "deepseek")
    with pytest.raises(ValueError, match="groq, gemini or ollama"):
        Settings.from_env()
    env("LLM_PROVIDER", "groq")
    env("SHOP_TRICKS", "late_fee,typo")
    with pytest.raises(ValueError, match="typo"):
        Settings.from_env()


def test_an_unreachable_ollama_is_reported():
    problem = Settings(ollama_url="http://127.0.0.1:9/v1").ollama_problem(timeout=1)
    assert problem is not None and "cannot reach Ollama" in problem


def test_the_app_builds_the_whole_backup_chain(env):
    from livekit.agents import llm

    from cart_guard.agent import language_model

    env("GROQ_API_KEY", "g")
    env("GEMINI_API_KEY", "m")
    chain = language_model(Settings.from_env(), ollama_ready=True)
    assert isinstance(chain, llm.FallbackAdapter)
    assert [m.model for m in chain._llm_instances] == [
        "gemini-3.5-flash-lite",
        "openai/gpt-oss-120b",
        "scout",
    ]
    assert not isinstance(language_model(Settings()), llm.FallbackAdapter)
