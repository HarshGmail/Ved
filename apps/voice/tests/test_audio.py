import io
import wave

import numpy as np
import pytest

from ved_voice.audio import (
    decode_audio,
    join_with_pauses,
    peak_normalise,
    resample,
    silence,
    sniff_container,
    wav_bytes,
)
from ved_voice.speech import AudioDecodeError, AudioTooLongError

RATE = 24000


@pytest.mark.parametrize(
    ("data", "container"),
    [
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", "wav"),
        (b"OggS\x00\x02", "ogg"),
        (b"\x1a\x45\xdf\xa3\x9f", "webm"),
        (b"\x00\x00\x00\x20ftypisom", "mp4"),
        (b"\x00\x00\x00\x20ftypM4A ", "mp4"),
        (b"RIFF\x00\x00\x00\x00AVI LIST", None),
        (b"plain text", None),
        (b"", None),
    ],
)
def test_containers_are_sniffed_from_magic_bytes(
    data: bytes, container: str | None
) -> None:
    assert sniff_container(data) == container


def test_wav_output_is_mono_16_bit_at_the_sample_rate() -> None:
    samples = np.linspace(-2.0, 2.0, RATE // 2, dtype=np.float32)

    with wave.open(io.BytesIO(wav_bytes(samples, RATE)), "rb") as reader:
        assert reader.getnchannels() == 1
        assert reader.getsampwidth() == 2
        assert reader.getframerate() == RATE
        assert reader.getnframes() == RATE // 2


def test_joined_clips_are_separated_by_pauses() -> None:
    first = np.ones(100, dtype=np.float32)
    second = np.ones(50, dtype=np.float32)

    joined = join_with_pauses([first, second], sample_rate=1000, pause_seconds=0.02)

    assert len(joined) == 100 + 20 + 50
    assert np.all(joined[100:120] == 0)


def test_silence_has_the_requested_length() -> None:
    assert len(silence(0.25, RATE)) == RATE // 4


def test_resampling_scales_the_length_by_the_rate_ratio() -> None:
    samples = np.ones(22050, dtype=np.float32)

    assert len(resample(samples, 22050, 24000)) == 24000


def test_resampling_to_the_same_rate_changes_nothing() -> None:
    samples = np.arange(10, dtype=np.float32)

    assert resample(samples, RATE, RATE) is samples


def test_resampling_nothing_gives_nothing() -> None:
    assert len(resample(np.zeros(0, dtype=np.float32), 22050, 24000)) == 0


def test_peak_normalising_scales_the_loudest_sample_to_the_peak() -> None:
    samples = np.array([0.1, -0.2, 0.05], dtype=np.float32)

    normalised = peak_normalise(samples, peak=0.8)

    assert float(np.max(np.abs(normalised))) == pytest.approx(0.8)


def test_peak_normalising_leaves_silence_alone() -> None:
    silent = np.zeros(10, dtype=np.float32)

    assert np.all(peak_normalise(silent) == 0)


def test_decoding_resamples_a_wav_to_the_requested_rate() -> None:
    wav = wav_bytes(np.full(8000, 0.3, dtype=np.float32), 8000)

    decoded = decode_audio(wav, 16000, max_seconds=5)

    assert len(decoded) == pytest.approx(16000, abs=64)


def test_decoding_rejects_audio_over_the_limit() -> None:
    wav = wav_bytes(np.full(8000 * 3, 0.3, dtype=np.float32), 8000)

    with pytest.raises(AudioTooLongError):
        decode_audio(wav, 8000, max_seconds=1)


def test_decoding_rejects_bytes_that_are_not_audio() -> None:
    with pytest.raises(AudioDecodeError):
        decode_audio(b"RIFF\x00\x00\x00\x00WAVE" + b"\x01" * 100, 8000, max_seconds=5)
