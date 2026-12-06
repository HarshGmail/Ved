import numpy as np
import pytest

from fakes import HINDI_SENTENCE, TELUGU_SENTENCE, FakeSynthesizer
from ved_voice.router import OUTPUT_SAMPLE_RATE, VoiceRouter
from ved_voice.schemas import Voice
from ved_voice.voices import script_language, voice_label

SLOW_RATE = 12000


class SlowSynthesizer:
    sample_rate = SLOW_RATE

    def voices(self) -> list[Voice]:
        return [
            Voice(
                id="xx_slow",
                name="Slow",
                language="en",
                gender="male",
                label="Slow (English, male)",
            )
        ]

    def synthesize(self, text: str, voice: str, speed: float) -> np.ndarray:
        return np.ones(SLOW_RATE, dtype=np.float32)


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Good evening, sir.", "en"),
        (TELUGU_SENTENCE, "te"),
        (HINDI_SENTENCE, "hi"),
        ("Call అమ్మ later.", "te"),
        ("1234 5678", "en"),
        ("", "en"),
    ],
)
def test_script_decides_the_language(text: str, language: str) -> None:
    assert script_language(text) == language


def test_labels_name_the_language_and_gender() -> None:
    assert voice_label("Rasa", "te", "male") == "Rasa (Telugu, male)"
    assert voice_label("George", "en", "male", "British English") == (
        "George (British English, male)"
    )


def test_the_router_lists_every_engine_voice() -> None:
    router = VoiceRouter([FakeSynthesizer(), SlowSynthesizer()])

    assert "xx_slow" in {voice.id for voice in router.voices()}
    assert "bm_george" in {voice.id for voice in router.voices()}


def test_the_router_resamples_to_one_output_rate() -> None:
    router = VoiceRouter([SlowSynthesizer()])

    samples = router.synthesize("Hi.", "xx_slow", 1.0)

    assert len(samples) == OUTPUT_SAMPLE_RATE


def test_the_router_rejects_a_voice_offered_twice() -> None:
    with pytest.raises(ValueError, match="offered twice"):
        VoiceRouter([FakeSynthesizer(), FakeSynthesizer()])


def test_the_router_sends_prefixed_voices_to_their_engine() -> None:
    plain = FakeSynthesizer()
    prefixed = FakeSynthesizer()
    router = VoiceRouter([plain], {"custom:": prefixed})

    router.synthesize("Hi.", "custom:abc", 1.0)
    router.synthesize("Hi.", "bm_george", 1.0)

    assert [call[1] for call in prefixed.calls] == ["custom:abc"]
    assert [call[1] for call in plain.calls] == ["bm_george"]
