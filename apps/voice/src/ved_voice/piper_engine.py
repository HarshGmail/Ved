import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from piper_tts import PiperVoice, SynthesisConfig

from ved_voice.audio import peak_normalise
from ved_voice.schemas import Voice
from ved_voice.voices import voice_label


@dataclass(frozen=True)
class PiperVoiceSpec:
    id: str
    name: str
    language: str
    gender: str
    model_file: str


PIPER_VOICES = (
    PiperVoiceSpec(
        "te_venkatesh", "Venkatesh", "te", "male", "te_IN-venkatesh-medium.onnx"
    ),
    PiperVoiceSpec(
        "te_padmavathi", "Padmavathi", "te", "female", "te_IN-padmavathi-medium.onnx"
    ),
)


class PiperSynthesizer:
    sample_rate: int

    def __init__(self, models_dir: Path, specs: tuple[PiperVoiceSpec, ...]) -> None:
        self._voices = {spec.id: spec for spec in specs}
        self._engines = {
            spec.id: PiperVoice.load(models_dir / spec.model_file) for spec in specs
        }
        rates = {engine.config.sample_rate for engine in self._engines.values()}
        if len(rates) != 1:
            raise ValueError("Piper voices must share one sample rate")
        self.sample_rate = rates.pop()
        self._lock = threading.Lock()

    def voices(self) -> list[Voice]:
        return [
            Voice(
                id=spec.id,
                name=spec.name,
                language=spec.language,
                gender=spec.gender,
                label=voice_label(spec.name, spec.language, spec.gender),
            )
            for spec in self._voices.values()
        ]

    def synthesize(self, text: str, voice: str, speed: float) -> NDArray[np.float32]:
        engine = self._engines[voice]
        settings = SynthesisConfig(length_scale=engine.config.length_scale / speed)
        with self._lock:
            chunks = [
                chunk.audio_float_array
                for chunk in engine.synthesize(text, syn_config=settings)
            ]
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return peak_normalise(np.concatenate(chunks).astype(np.float32))
