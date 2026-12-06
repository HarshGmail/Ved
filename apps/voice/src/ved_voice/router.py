from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray

from ved_voice.audio import resample
from ved_voice.schemas import Voice
from ved_voice.speech import SpeechSynthesizer

OUTPUT_SAMPLE_RATE = 24000


class VoiceRouter:
    sample_rate = OUTPUT_SAMPLE_RATE

    def __init__(
        self,
        engines: Sequence[SpeechSynthesizer],
        prefixed_engines: Mapping[str, SpeechSynthesizer] | None = None,
    ) -> None:
        self._voices: list[Voice] = []
        self._engine_by_voice: dict[str, SpeechSynthesizer] = {}
        for engine in engines:
            for voice in engine.voices():
                if voice.id in self._engine_by_voice:
                    raise ValueError(f"Voice {voice.id!r} is offered twice")
                self._engine_by_voice[voice.id] = engine
                self._voices.append(voice)
        self._prefixed_engines = dict(prefixed_engines or {})

    def voices(self) -> list[Voice]:
        return list(self._voices)

    def synthesize(self, text: str, voice: str, speed: float) -> NDArray[np.float32]:
        engine = self._engine_for(voice)
        samples = engine.synthesize(text, voice, speed)
        return resample(samples, engine.sample_rate, self.sample_rate)

    def _engine_for(self, voice: str) -> SpeechSynthesizer:
        for prefix, engine in self._prefixed_engines.items():
            if voice.startswith(prefix):
                return engine
        return self._engine_by_voice[voice]
