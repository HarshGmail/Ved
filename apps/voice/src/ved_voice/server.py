from pathlib import Path

from fastapi import FastAPI
from pydantic_settings import BaseSettings, SettingsConfigDict

from ved_voice.app import create_app
from ved_voice.conversion import OpenVoiceConverter
from ved_voice.custom_voices import CUSTOM_PREFIX, ClonedVoices, CustomVoiceStore
from ved_voice.kokoro_engine import KokoroSynthesizer
from ved_voice.piper_engine import PIPER_VOICES, PiperSynthesizer
from ved_voice.rasa_engine import RasaSynthesizer
from ved_voice.router import VoiceRouter
from ved_voice.service import VoiceService
from ved_voice.whisper_engine import FasterWhisperRecognizer

MODELS_DIR = Path("/opt/models")
CLONE_BASE_VOICES = {
    ("en", "male"): "bm_george",
    ("en", "female"): "bf_emma",
    ("hi", "male"): "hm_omega",
    ("hi", "female"): "hf_alpha",
    ("te", "male"): "te_rasa_male",
    ("te", "female"): "te_rasa_female",
}


class VoiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VED_VOICE_")

    kokoro_model_path: Path = MODELS_DIR / "kokoro" / "kokoro-v1.0.int8.onnx"
    kokoro_voices_path: Path = MODELS_DIR / "kokoro" / "voices-v1.0.bin"
    piper_models_path: Path = MODELS_DIR / "piper"
    rasa_model_path: Path = MODELS_DIR / "indic-tiny-tts-telugu"
    whisper_model_path: Path = MODELS_DIR / "whisper-small"
    openvoice_source_path: Path = MODELS_DIR / "openvoice-source"
    openvoice_model_path: Path = MODELS_DIR / "openvoice-v2" / "converter"
    custom_voices_path: Path = Path("/data/custom-voices")
    cloning: bool = True
    default_voice: str = "bm_george"
    default_telugu_voice: str = "te_rasa_male"
    default_hindi_voice: str = "hm_omega"
    speech_concurrency: int = 2
    transcription_concurrency: int = 1
    transcription_threads: int = 4
    rasa_threads: int = 2
    conversion_threads: int = 4


def build_cloned_voices(
    settings: VoiceSettings, router: VoiceRouter
) -> ClonedVoices | None:
    if not settings.cloning:
        return None
    installed = {voice.id for voice in router.voices()}
    base_voices = {
        key: voice for key, voice in CLONE_BASE_VOICES.items() if voice in installed
    }
    return ClonedVoices(
        CustomVoiceStore(settings.custom_voices_path),
        OpenVoiceConverter(
            settings.openvoice_source_path,
            settings.openvoice_model_path,
            threads=settings.conversion_threads,
        ),
        router,
        base_voices,
    )


def build_app() -> FastAPI:
    settings = VoiceSettings()
    stock = VoiceRouter(
        [
            KokoroSynthesizer(settings.kokoro_model_path, settings.kokoro_voices_path),
            PiperSynthesizer(settings.piper_models_path, PIPER_VOICES),
            RasaSynthesizer(settings.rasa_model_path, threads=settings.rasa_threads),
        ]
    )
    cloned = build_cloned_voices(settings, stock)
    synthesizer = VoiceRouter(
        [stock], {CUSTOM_PREFIX: cloned} if cloned is not None else None
    )
    service = VoiceService(
        synthesizer,
        FasterWhisperRecognizer(
            settings.whisper_model_path, threads=settings.transcription_threads
        ),
        default_voices={
            "en": settings.default_voice,
            "te": settings.default_telugu_voice,
            "hi": settings.default_hindi_voice,
        },
        speech_concurrency=settings.speech_concurrency,
        transcription_concurrency=settings.transcription_concurrency,
        cloned=cloned,
    )
    return create_app(service)


app = build_app()
