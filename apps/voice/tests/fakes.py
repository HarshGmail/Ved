from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from ved_voice.app import create_app
from ved_voice.custom_voices import CUSTOM_PREFIX, ClonedVoices, CustomVoiceStore
from ved_voice.router import VoiceRouter
from ved_voice.schemas import Voice
from ved_voice.service import VoiceService
from ved_voice.speech import AudioTooLongError, Transcript

SAMPLE_RATE = 24000
CONVERTER_RATE = 22050
ENGLISH_VOICE = Voice(
    id="bm_george",
    name="George",
    language="en",
    gender="male",
    label="George (British English, male)",
)
ENGLISH_FEMALE_VOICE = Voice(
    id="bf_emma",
    name="Emma",
    language="en",
    gender="female",
    label="Emma (British English, female)",
)
HINDI_VOICE = Voice(
    id="hf_alpha",
    name="Alpha",
    language="hi",
    gender="female",
    label="Alpha (Hindi, female)",
)
TELUGU_VOICE = Voice(
    id="te_rasa_male",
    name="Rasa",
    language="te",
    gender="male",
    label="Rasa (Telugu, male)",
)
TELUGU_FEMALE_VOICE = Voice(
    id="te_rasa_female",
    name="Rasa",
    language="te",
    gender="female",
    label="Rasa (Telugu, female)",
)
ALL_VOICES = [
    ENGLISH_VOICE,
    ENGLISH_FEMALE_VOICE,
    HINDI_VOICE,
    TELUGU_VOICE,
    TELUGU_FEMALE_VOICE,
]
DEFAULT_VOICES = {"en": "bm_george", "te": "te_rasa_male", "hi": "hf_alpha"}
CLONE_BASE_VOICES = {
    ("en", "male"): "bm_george",
    ("en", "female"): "bf_emma",
    ("hi", "female"): "hf_alpha",
    ("te", "male"): "te_rasa_male",
    ("te", "female"): "te_rasa_female",
}
WEBM_AUDIO = b"\x1a\x45\xdf\xa3" + b"\x00" * 64
WAV_AUDIO = b"RIFF" + b"\x00\x00\x00\x00" + b"WAVE" + b"\x00" * 64
TELUGU_SENTENCE = "ఈ రోజు వాతావరణం చాలా బాగుంది."
HINDI_SENTENCE = "आज मौसम बहुत अच्छा है।"


class FakeSynthesizer:
    sample_rate = SAMPLE_RATE

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, float]] = []

    def voices(self) -> list[Voice]:
        return list(ALL_VOICES)

    def synthesize(self, text: str, voice: str, speed: float) -> np.ndarray:
        self.calls.append((text, voice, speed))
        return np.full(SAMPLE_RATE // 10, 0.5, dtype=np.float32)


class FakeRecognizer:
    def __init__(self, text: str = "hello there", duration: float = 1.5) -> None:
        self.text = text
        self.duration = duration
        self.calls: list[tuple[bytes, str | None, float]] = []

    def transcribe(
        self, audio: bytes, language: str | None, max_seconds: float
    ) -> Transcript:
        self.calls.append((audio, language, max_seconds))
        if self.duration > max_seconds:
            raise AudioTooLongError(max_seconds)
        return Transcript(
            text=self.text,
            language=language or "en",
            duration_seconds=self.duration,
        )


class FakeConverter:
    sample_rate = CONVERTER_RATE

    def __init__(self) -> None:
        self.embedded: list[int] = []
        self.converted: list[tuple[float, float]] = []

    def embed(self, samples: np.ndarray) -> np.ndarray:
        self.embedded.append(len(samples))
        return np.full((1, 4, 1), float(np.mean(samples)), dtype=np.float32)

    def convert(
        self, samples: np.ndarray, source: np.ndarray, target: np.ndarray
    ) -> np.ndarray:
        self.converted.append((float(source[0, 0, 0]), float(target[0, 0, 0])))
        return samples * 0.5


def client_for(
    synthesizer: FakeSynthesizer,
    recognizer,
    cloned: ClonedVoices | None = None,
) -> TestClient:
    routed = (
        synthesizer
        if cloned is None
        else VoiceRouter([synthesizer], {CUSTOM_PREFIX: cloned})
    )
    service = VoiceService(
        routed,
        recognizer,
        default_voices=DEFAULT_VOICES,
        speech_concurrency=2,
        transcription_concurrency=1,
        cloned=cloned,
    )
    return TestClient(create_app(service))


def cloned_voices_for(
    synthesizer: FakeSynthesizer, converter: FakeConverter, root: Path
) -> ClonedVoices:
    return ClonedVoices(
        CustomVoiceStore(root), converter, synthesizer, CLONE_BASE_VOICES
    )
