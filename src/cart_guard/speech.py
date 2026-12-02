"""Speech on this PC: Whisper listens, and a voice built into Windows replies.

No key is needed. Whisper's model is downloaded once, on first use. Neither part
streams; ``AgentSession`` adds that with voice detection and sentence splitting.
"""

from __future__ import annotations

import asyncio
import functools
import io

from faster_whisper import WhisperModel
from livekit import rtc
from livekit.agents import (
    DEFAULT_API_CONNECT_OPTIONS,
    NOT_GIVEN,
    APIConnectOptions,
    LanguageCode,
    stt,
    tts,
    utils,
)
from winrt.windows.media.speechsynthesis import SpeechSynthesizer
from winrt.windows.storage.streams import DataReader

# What the Windows voices produce natively.
_TTS_SAMPLE_RATE = 16_000


@functools.cache
def load_whisper(model: str) -> WhisperModel:
    """Load (and on first use download) a Whisper model, once per process.

    CPU on purpose: the GPU is left to Ollama, whose model is the slow stage.
    """
    return WhisperModel(model, device="cpu", compute_type="int8")


class WhisperSTT(stt.STT):
    def __init__(self, *, model: str, language: str) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self._model_name = model
        self._language = language

    @property
    def model(self) -> str:
        return self._model_name

    @property
    def provider(self) -> str:
        return "faster-whisper"

    def _transcribe(self, wav: bytes) -> str:
        segments, _ = load_whisper(self._model_name).transcribe(
            io.BytesIO(wav), language=self._language, beam_size=1
        )
        # `segments` is a generator: the decoding happens here.
        return " ".join(segment.text.strip() for segment in segments)

    async def _recognize_impl(
        self,
        buffer: utils.AudioBuffer,
        *,
        language=NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        wav = rtc.combine_audio_frames(buffer).to_wav_bytes()
        text = await asyncio.to_thread(self._transcribe, wav)
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[stt.SpeechData(text=text, language=LanguageCode(self._language))],
        )


class WindowsTTS(tts.TTS):
    def __init__(self, *, voice: str) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=_TTS_SAMPLE_RATE,
            num_channels=1,
        )
        installed = list(SpeechSynthesizer.all_voices)
        match = [v for v in installed if voice.lower() in v.display_name.lower()]
        if not match:
            names = ", ".join(v.display_name for v in installed)
            raise ValueError(f"TTS_VOICE '{voice}' is not installed. Windows has: {names}")
        self._voice = match[0]

    @property
    def model(self) -> str:
        return self._voice.display_name

    @property
    def provider(self) -> str:
        return "windows"

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        return _WindowsStream(tts=self, input_text=text, conn_options=conn_options)

    async def render_wav(self, text: str) -> bytes:
        synthesizer = SpeechSynthesizer()
        synthesizer.voice = self._voice
        stream = await synthesizer.synthesize_text_to_stream_async(text)
        reader = DataReader(stream.get_input_stream_at(0))
        wav = bytearray(await reader.load_async(stream.size))
        reader.read_bytes(wav)
        return bytes(wav)


class _WindowsStream(tts.ChunkedStream):
    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        assert isinstance(self._tts, WindowsTTS)
        wav = await self._tts.render_wav(self.input_text)
        output_emitter.initialize(
            request_id=utils.shortuuid(),
            sample_rate=self._tts.sample_rate,
            num_channels=self._tts.num_channels,
            mime_type="audio/wav",
        )
        output_emitter.push(wav)
        output_emitter.flush()
