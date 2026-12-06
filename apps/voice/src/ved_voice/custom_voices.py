import json
import shutil
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from ved_voice.audio import decode_audio, resample, wav_bytes
from ved_voice.limits import MAX_AUDIO_SECONDS
from ved_voice.schemas import Voice
from ved_voice.speech import (
    AudioTooShortError,
    SpeechSynthesizer,
    VoiceConverter,
)
from ved_voice.voices import DEFAULT_LANGUAGE, script_language

CUSTOM_PREFIX = "custom:"
MIN_SAMPLE_SECONDS = 10.0
GENDERS = ("male", "female")
SAMPLE_FILE = "sample.wav"
EMBEDDING_FILE = "embedding.npy"
METADATA_FILE = "meta.json"
PARTIAL_PREFIX = ".partial-"
BASE_SPEED = 1.0
ENROLMENT_TEXTS = {
    "en": (
        "The quick brown fox jumps over the lazy dog near the old river bank. "
        "Please remind me to call my sister tomorrow morning at half past seven."
    ),
    "te": (
        "ఈ రోజు వాతావరణం చాలా బాగుంది, సాయంత్రం మనం పార్కుకు వెళ్దామా? "
        "రేపు ఉదయం ఏడు గంటలకు నన్ను నిద్ర లేపండి."
    ),
    "hi": ("आज मौसम बहुत अच्छा है, शाम को हम पार्क चलें? कल सुबह सात बजे मुझे जगा देना।"),
}


@dataclass(frozen=True)
class CustomVoice:
    id: str
    gender: str
    embedding: NDArray[np.float32]


def parse_voice_id(voice: str) -> str | None:
    if not voice.startswith(CUSTOM_PREFIX):
        return None
    try:
        return str(uuid.UUID(voice.removeprefix(CUSTOM_PREFIX)))
    except ValueError:
        return None


class CustomVoiceStore:
    def __init__(self, root: Path) -> None:
        self._root = root
        root.mkdir(parents=True, exist_ok=True)

    def save(
        self,
        voice_id: str,
        samples: NDArray[np.float32],
        sample_rate: int,
        gender: str,
        embedding: NDArray[np.float32],
    ) -> None:
        partial = self._root / f"{PARTIAL_PREFIX}{voice_id}"
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir()
        (partial / SAMPLE_FILE).write_bytes(wav_bytes(samples, sample_rate))
        np.save(partial / EMBEDDING_FILE, embedding, allow_pickle=False)
        (partial / METADATA_FILE).write_text(
            json.dumps({"gender": gender}), encoding="utf-8"
        )
        partial.rename(self._root / voice_id)

    def load(self, voice_id: str) -> CustomVoice | None:
        folder = self._root / voice_id
        if not folder.is_dir():
            return None
        metadata = json.loads((folder / METADATA_FILE).read_text(encoding="utf-8"))
        embedding = np.load(folder / EMBEDDING_FILE, allow_pickle=False)
        return CustomVoice(id=voice_id, gender=metadata["gender"], embedding=embedding)

    def delete(self, voice_id: str) -> None:
        shutil.rmtree(self._root / voice_id, ignore_errors=True)


class ClonedVoices:
    def __init__(
        self,
        store: CustomVoiceStore,
        converter: VoiceConverter,
        base: SpeechSynthesizer,
        base_voices: Mapping[tuple[str, str], str],
    ) -> None:
        self._store = store
        self._converter = converter
        self._base = base
        self._base_voices = dict(base_voices)
        self._source_embeddings: dict[str, NDArray[np.float32]] = {}
        self._source_lock = threading.Lock()
        self.sample_rate = converter.sample_rate

    def voices(self) -> list[Voice]:
        return []

    def exists(self, voice_id: str) -> bool:
        return self._store.load(voice_id) is not None

    def enrol(self, voice_id: str, audio: bytes, gender: str) -> float:
        samples = decode_audio(audio, self.sample_rate, MAX_AUDIO_SECONDS)
        seconds = len(samples) / self.sample_rate
        if seconds < MIN_SAMPLE_SECONDS:
            raise AudioTooShortError(MIN_SAMPLE_SECONDS)
        embedding = self._converter.embed(samples)
        self._store.save(voice_id, samples, self.sample_rate, gender, embedding)
        return seconds

    def delete(self, voice_id: str) -> None:
        self._store.delete(voice_id)

    def synthesize(self, text: str, voice: str, speed: float) -> NDArray[np.float32]:
        voice_id = parse_voice_id(voice)
        custom = self._store.load(voice_id) if voice_id else None
        if custom is None:
            raise KeyError(voice)
        base_voice = self._base_voice_for(text, custom.gender)
        spoken = self._base.synthesize(text, base_voice, speed)
        samples = resample(spoken, self._base.sample_rate, self.sample_rate)
        return self._converter.convert(
            samples, self._source_embedding(base_voice), custom.embedding
        )

    def _base_voice_for(self, text: str, gender: str) -> str:
        language = script_language(text)
        return (
            self._base_voices.get((language, gender))
            or self._base_voices[(DEFAULT_LANGUAGE, gender)]
        )

    def _source_embedding(self, base_voice: str) -> NDArray[np.float32]:
        with self._source_lock:
            cached = self._source_embeddings.get(base_voice)
            if cached is None:
                language = next(
                    language
                    for (language, _), voice in self._base_voices.items()
                    if voice == base_voice
                )
                spoken = self._base.synthesize(
                    ENROLMENT_TEXTS[language], base_voice, BASE_SPEED
                )
                cached = self._converter.embed(
                    resample(spoken, self._base.sample_rate, self.sample_rate)
                )
                self._source_embeddings[base_voice] = cached
            return cached
