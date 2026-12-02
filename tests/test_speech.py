"""Whisper's guesses are dropped, and real speech gets through."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cart_guard import speech


def _segment(text: str, *, no_speech: float, logprob: float):
    return SimpleNamespace(text=text, no_speech_prob=no_speech, avg_logprob=logprob)


@pytest.fixture
def transcribe(monkeypatch: pytest.MonkeyPatch):
    def run(*segments):
        model = SimpleNamespace(transcribe=lambda *a, **k: (iter(segments), None))
        monkeypatch.setattr(speech, "load_whisper", lambda name: model)
        return speech.WhisperSTT(model="base.en", language="en")._transcribe(b"")

    return run


def test_confident_speech_is_kept(transcribe):
    assert transcribe(_segment(" Yes, keep it. ", no_speech=0.02, logprob=-0.2)) == "Yes, keep it."


def test_guesses_from_noise_are_dropped(transcribe):
    text = transcribe(
        _segment("Find wireless headphones.", no_speech=0.05, logprob=-0.3),
        _segment("Thank you.", no_speech=0.8, logprob=-0.4),
        _segment("Bye guys.", no_speech=0.1, logprob=-1.4),
    )
    assert text == "Find wireless headphones."


def test_whisper_is_asked_to_skip_silence_and_not_chain_guesses(monkeypatch):
    seen = {}

    def fake_transcribe(audio, **options):
        seen.update(options)
        return iter(()), None

    model = SimpleNamespace(transcribe=fake_transcribe)
    monkeypatch.setattr(speech, "load_whisper", lambda name: model)
    speech.WhisperSTT(model="base.en", language="en")._transcribe(b"")
    assert seen["vad_filter"] is True and seen["condition_on_previous_text"] is False
    assert "Yes, keep it." in seen["initial_prompt"]
