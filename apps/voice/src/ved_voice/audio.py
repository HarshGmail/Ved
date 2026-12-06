import io
import wave
from collections.abc import Sequence

import av
import numpy as np
from numpy.typing import NDArray

from ved_voice.speech import AudioDecodeError, AudioTooLongError

DECODE_LAYOUT = "mono"
DECODE_FORMAT = "flt"
DEFAULT_PEAK = 0.9
SILENCE_FLOOR = 1e-6
PCM_16_SAMPLE_WIDTH_BYTES = 2
PCM_16_PEAK = 32767
RIFF_MAGIC = b"RIFF"
WAVE_MAGIC = b"WAVE"
OGG_MAGIC = b"OggS"
EBML_MAGIC = b"\x1a\x45\xdf\xa3"
MP4_BOX_TYPE = b"ftyp"
MP4_BOX_TYPE_OFFSET = 4
RIFF_FORM_TYPE_OFFSET = 8

WAV = "wav"
OGG = "ogg"
WEBM = "webm"
MP4 = "mp4"


def sniff_container(data: bytes) -> str | None:
    if data[:4] == RIFF_MAGIC and data[RIFF_FORM_TYPE_OFFSET:12] == WAVE_MAGIC:
        return WAV
    if data[:4] == OGG_MAGIC:
        return OGG
    if data[:4] == EBML_MAGIC:
        return WEBM
    if data[MP4_BOX_TYPE_OFFSET : MP4_BOX_TYPE_OFFSET + 4] == MP4_BOX_TYPE:
        return MP4
    return None


def silence(seconds: float, sample_rate: int) -> NDArray[np.float32]:
    return np.zeros(round(seconds * sample_rate), dtype=np.float32)


def join_with_pauses(
    clips: Sequence[NDArray[np.float32]], sample_rate: int, pause_seconds: float
) -> NDArray[np.float32]:
    pause = silence(pause_seconds, sample_rate)
    pieces: list[NDArray[np.float32]] = []
    for clip in clips:
        if pieces:
            pieces.append(pause)
        pieces.append(clip)
    return np.concatenate(pieces)


def wav_bytes(samples: NDArray[np.float32], sample_rate: int) -> bytes:
    pcm = (np.clip(samples, -1.0, 1.0) * PCM_16_PEAK).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(PCM_16_SAMPLE_WIDTH_BYTES)
        writer.setframerate(sample_rate)
        writer.writeframes(pcm.tobytes())
    return buffer.getvalue()


def resample(
    samples: NDArray[np.float32], source_rate: int, target_rate: int
) -> NDArray[np.float32]:
    if source_rate == target_rate or len(samples) == 0:
        return samples
    target_length = round(len(samples) * target_rate / source_rate)
    positions = np.linspace(0, len(samples) - 1, target_length)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


def peak_normalise(
    samples: NDArray[np.float32], peak: float = DEFAULT_PEAK
) -> NDArray[np.float32]:
    loudest = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if loudest < SILENCE_FLOOR:
        return samples
    return (samples * (peak / loudest)).astype(np.float32)


def decode_audio(
    data: bytes, sample_rate: int, max_seconds: float
) -> NDArray[np.float32]:
    resampler = av.AudioResampler(
        format=DECODE_FORMAT, layout=DECODE_LAYOUT, rate=sample_rate
    )
    pieces: list[NDArray[np.float32]] = []
    decoded = 0
    try:
        with av.open(io.BytesIO(data)) as container:
            if not container.streams.audio:
                raise AudioDecodeError()
            for frame in container.decode(audio=0):
                for converted in resampler.resample(frame):
                    chunk = converted.to_ndarray().reshape(-1)
                    pieces.append(chunk)
                    decoded += len(chunk)
                if decoded > max_seconds * sample_rate:
                    raise AudioTooLongError(max_seconds)
            for converted in resampler.resample(None):
                pieces.append(converted.to_ndarray().reshape(-1))
    except (av.FFmpegError, ValueError) as error:
        raise AudioDecodeError() from error
    if not pieces:
        raise AudioDecodeError()
    return np.concatenate(pieces).astype(np.float32)
