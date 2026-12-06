import asyncio
from collections.abc import Mapping

from ved_voice.audio import join_with_pauses, sniff_container, wav_bytes
from ved_voice.custom_voices import (
    CUSTOM_PREFIX,
    GENDERS,
    MIN_SAMPLE_SECONDS,
    ClonedVoices,
    parse_voice_id,
)
from ved_voice.limits import MAX_AUDIO_BYTES, MAX_AUDIO_SECONDS, MIB
from ved_voice.schemas import (
    CustomVoiceCreated,
    SpeakRequest,
    StatusResponse,
    TranscriptResponse,
    Voice,
)
from ved_voice.speech import (
    AudioDecodeError,
    AudioTooLongError,
    AudioTooShortError,
    SpeechRecognizer,
    SpeechSynthesizer,
    Transcript,
)
from ved_voice.speech_text import clean_for_speech, split_sentences
from ved_voice.voices import DEFAULT_LANGUAGE, script_language

SENTENCE_PAUSE_SECONDS = 0.25
AUTO_LANGUAGE = "auto"
LANGUAGE_HINTS = ("en", "hi", "te", AUTO_LANGUAGE)
EMPTY_AUDIO = "The audio is empty."
UNSUPPORTED_AUDIO = "Send WAV, WebM, Ogg, MP4 or M4A audio."
NOTHING_TO_SAY = "There is nothing to say once markup is removed."
UNDECODABLE_AUDIO = "Could not decode the audio."
CLONING_UNAVAILABLE = "Custom voices are not available on this server."
INVALID_VOICE_ID = "A custom voice id must be a UUID."
INVALID_GENDER = "Gender must be male or female."


class RequestRejectedError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def language_hint(language: str | None) -> str | None:
    normalised = (language or AUTO_LANGUAGE).strip().lower()
    if normalised == AUTO_LANGUAGE:
        return None
    if normalised not in LANGUAGE_HINTS:
        allowed = ", ".join(LANGUAGE_HINTS)
        raise RequestRejectedError(400, f"Language must be one of {allowed}.")
    return normalised


class VoiceService:
    def __init__(
        self,
        synthesizer: SpeechSynthesizer,
        recognizer: SpeechRecognizer,
        *,
        default_voices: Mapping[str, str],
        speech_concurrency: int,
        transcription_concurrency: int,
        cloned: ClonedVoices | None = None,
    ) -> None:
        self._synthesizer = synthesizer
        self._recognizer = recognizer
        self._voices = {voice.id: voice for voice in synthesizer.voices()}
        for default in default_voices.values():
            if default not in self._voices:
                raise ValueError(f"Default voice {default!r} is not installed")
        if DEFAULT_LANGUAGE not in default_voices:
            raise ValueError("An English default voice is required")
        self._default_voices = dict(default_voices)
        self._cloned = cloned
        self._speech_gate = asyncio.Semaphore(speech_concurrency)
        self._transcription_gate = asyncio.Semaphore(transcription_concurrency)
        self._cloning_gate = asyncio.Semaphore(1)

    def status(self) -> StatusResponse:
        return StatusResponse(
            stt=True,
            tts_languages=sorted({voice.language for voice in self._voices.values()}),
            default_voice=self._default_voices[DEFAULT_LANGUAGE],
            default_voices=self._default_voices,
            voices=self.voices(),
            cloning=self._cloned is not None,
        )

    def voices(self) -> list[Voice]:
        return list(self._voices.values())

    async def speak(self, request: SpeakRequest) -> bytes:
        sentences = split_sentences(clean_for_speech(request.text))
        if not sentences:
            raise RequestRejectedError(422, NOTHING_TO_SAY)
        requested = self._requested_voice(request.voice)
        async with self._speech_gate:
            return await asyncio.to_thread(
                self._render_wav, sentences, requested, request.speed
            )

    async def add_custom_voice(
        self, voice_id: str, audio: bytes, gender: str
    ) -> CustomVoiceCreated:
        cloned = self._cloning()
        canonical = self._canonical_custom_id(voice_id)
        if gender not in GENDERS:
            raise RequestRejectedError(400, INVALID_GENDER)
        self._check_upload(audio)
        async with self._cloning_gate:
            seconds = await self._enrol_in_thread(cloned, canonical, audio, gender)
        return CustomVoiceCreated(id=canonical, duration_seconds=round(seconds, 2))

    async def delete_custom_voice(self, voice_id: str) -> None:
        cloned = self._cloning()
        canonical = self._canonical_custom_id(voice_id)
        await asyncio.to_thread(cloned.delete, canonical)

    async def transcribe(
        self, audio: bytes, language: str | None
    ) -> TranscriptResponse:
        self._check_upload(audio)
        hint = language_hint(language)
        async with self._transcription_gate:
            transcript = await self._transcribe_in_thread(audio, hint)
        return TranscriptResponse(
            text=transcript.text,
            language=transcript.language,
            duration_seconds=transcript.duration_seconds,
        )

    def _check_upload(self, audio: bytes) -> None:
        if not audio:
            raise RequestRejectedError(422, EMPTY_AUDIO)
        if len(audio) > MAX_AUDIO_BYTES:
            raise RequestRejectedError(
                413, f"Audio is larger than {MAX_AUDIO_BYTES // MIB} MB."
            )
        if sniff_container(audio) is None:
            raise RequestRejectedError(415, UNSUPPORTED_AUDIO)

    def _cloning(self) -> ClonedVoices:
        if self._cloned is None:
            raise RequestRejectedError(503, CLONING_UNAVAILABLE)
        return self._cloned

    def _canonical_custom_id(self, voice_id: str) -> str:
        canonical = parse_voice_id(f"{CUSTOM_PREFIX}{voice_id}")
        if canonical is None:
            raise RequestRejectedError(400, INVALID_VOICE_ID)
        return canonical

    async def _enrol_in_thread(
        self, cloned: ClonedVoices, voice_id: str, audio: bytes, gender: str
    ) -> float:
        try:
            return await asyncio.to_thread(cloned.enrol, voice_id, audio, gender)
        except AudioTooLongError as error:
            raise RequestRejectedError(
                413, f"Audio is longer than {MAX_AUDIO_SECONDS:g} seconds."
            ) from error
        except AudioTooShortError as error:
            raise RequestRejectedError(
                422,
                f"Audio is shorter than {MIN_SAMPLE_SECONDS:g} seconds. "
                "Send a longer sample.",
            ) from error
        except AudioDecodeError as error:
            raise RequestRejectedError(422, UNDECODABLE_AUDIO) from error

    async def _transcribe_in_thread(self, audio: bytes, hint: str | None) -> Transcript:
        try:
            return await asyncio.to_thread(
                self._recognizer.transcribe, audio, hint, MAX_AUDIO_SECONDS
            )
        except AudioTooLongError as error:
            raise RequestRejectedError(
                413, f"Audio is longer than {MAX_AUDIO_SECONDS:g} seconds."
            ) from error
        except AudioDecodeError as error:
            raise RequestRejectedError(422, UNDECODABLE_AUDIO) from error

    def _render_wav(
        self, sentences: list[str], requested: str | None, speed: float
    ) -> bytes:
        clips = [
            self._synthesizer.synthesize(
                sentence, requested or self._default_voice_for(sentence), speed
            )
            for sentence in sentences
        ]
        samples = join_with_pauses(
            clips, self._synthesizer.sample_rate, SENTENCE_PAUSE_SECONDS
        )
        return wav_bytes(samples, self._synthesizer.sample_rate)

    def _default_voice_for(self, sentence: str) -> str:
        language = script_language(sentence)
        return (
            self._default_voices.get(language) or self._default_voices[DEFAULT_LANGUAGE]
        )

    def _requested_voice(self, requested: str | None) -> str | None:
        if requested is None:
            return None
        if requested.startswith(CUSTOM_PREFIX):
            voice_id = parse_voice_id(requested)
            cloned = self._cloned
            if cloned is None or voice_id is None or not cloned.exists(voice_id):
                raise RequestRejectedError(404, f"Unknown custom voice {requested!r}.")
            return f"{CUSTOM_PREFIX}{voice_id}"
        if requested not in self._voices:
            raise RequestRejectedError(
                400,
                f"Unknown voice {requested!r}. GET /voices lists the available voices.",
            )
        return requested
