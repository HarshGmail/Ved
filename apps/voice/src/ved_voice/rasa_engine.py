import sys
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from ved_voice.audio import peak_normalise
from ved_voice.schemas import Voice
from ved_voice.voices import voice_label

SAMPLE_RATE = 24000
RASA_NAME = "Rasa"
RASA_LANGUAGE = "te"
RASA_VOICES = {"te_rasa_male": "male", "te_rasa_female": "female"}
FIXED_NOISE_SEED = 0


class RasaSynthesizer:
    sample_rate = SAMPLE_RATE

    def __init__(self, folder: Path, *, threads: int) -> None:
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
        from indic_tiny_tts import TinyTTSOnnx

        self._engine = TinyTTSOnnx.from_pretrained(str(folder), threads=threads)

    def voices(self) -> list[Voice]:
        return [
            Voice(
                id=voice_id,
                name=RASA_NAME,
                language=RASA_LANGUAGE,
                gender=gender,
                label=voice_label(RASA_NAME, RASA_LANGUAGE, gender),
            )
            for voice_id, gender in RASA_VOICES.items()
        ]

    def synthesize(self, text: str, voice: str, speed: float) -> NDArray[np.float32]:
        samples = self._engine.synthesize(
            text, voice=RASA_VOICES[voice], speed=speed, seed=FIXED_NOISE_SEED
        )
        return peak_normalise(np.asarray(samples, dtype=np.float32))
