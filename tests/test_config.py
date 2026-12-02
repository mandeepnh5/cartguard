"""Choosing a model from what is in .env."""

from __future__ import annotations

import pytest

from cart_guard.config import Settings


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch):
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY", "LLM_PROVIDER", "LLM_MODEL", "SHOP_TRICKS"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch.setenv


@pytest.mark.parametrize(
    ("keys", "provider", "backup"),
    [
        ({"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, "groq", "gemini"),
        ({"GEMINI_API_KEY": "m"}, "gemini", None),
        ({"GROQ_API_KEY": "g"}, "groq", None),
        ({}, "ollama", None),
    ],
)
def test_the_first_service_with_a_key_is_used(env, keys, provider, backup):
    for name, value in keys.items():
        env(name, value)
    settings = Settings.from_env()
    assert settings.provider == provider
    assert (settings.backup().provider if settings.backup() else None) == backup


def test_a_backup_uses_its_own_key_url_and_model(env):
    env("GROQ_API_KEY", "g")
    env("GEMINI_API_KEY", "m")
    env("LLM_MODEL", "openai/gpt-oss-20b")
    backup = Settings.from_env().backup()
    assert (backup.api_key, backup.model) == ("m", "gemini-3.5-flash-lite")
    assert "googleapis.com" in backup.base_url


def test_ollama_needs_no_key_and_has_no_backup(env):
    env("GROQ_API_KEY", "g")
    env("LLM_PROVIDER", "ollama")
    settings = Settings.from_env()
    assert settings.api_key == "ollama" and settings.base_url.startswith("http://127.0.0.1")


def test_mistakes_in_settings_are_explained(env):
    env("LLM_PROVIDER", "deepseek")
    with pytest.raises(ValueError, match="groq, gemini or ollama"):
        Settings.from_env()
    env("LLM_PROVIDER", "groq")
    env("SHOP_TRICKS", "late_fee,typo")
    with pytest.raises(ValueError, match="typo"):
        Settings.from_env()
