# Voice service

`ved-voice`: FastAPI on 8300, Python 3.13, managed by **uv**. Text to speech and
speech recognition, CPU only, no port published; only the backend calls it. Look
topics up in `../../docs/index.json` (`voice-service`, `custom-voices`) first.

## Rules

- **Speech stays on the home server.** No cloud engine. A new engine is a module
  with `voices()`, `sample_rate` and `synthesize()` (the `SpeechSynthesizer`
  protocol), registered in `server.py`; nothing else changes.
- **Every model is pinned by URL and sha256 in `Dockerfile`** and baked in at
  build time; `HF_HUB_OFFLINE=1` at runtime. The Telugu Rasa package is pinned
  file by file in `rasa-telugu.sha256` (regenerate it from a clean download, never
  from a directory Python has touched: `__pycache__` files are not on the server).
- **Engines.** Kokoro: English and Hindi. Piper: Telugu Venkatesh (male) and
  Padmavathi (female), CC-BY-4.0. Rasa (indic-tiny-tts, CC-BY-4.0): Telugu male and
  female. Piper's Hindi voices are CC-BY-NC-SA or IIT-M licensed, so they are not
  offered. Every engine runs through `VoiceRouter`, which resamples to 24 kHz.
- **Voices carry a friendly `label`** and `/status` lists all of them plus a default
  per language (`default_voices`). A request with no voice gets the default for the
  script of each sentence (`script_language`).
- **Custom voices are zero-shot: a standard voice speaks, OpenVoice v2's tone colour
  converter re-voices it.** The base voice follows the sentence's script and the
  voice's gender (`CLONE_BASE_VOICES`). `custom:<uuid>` ids only; the id is parsed
  to a canonical UUID before it touches a path. The sample (`sample.wav`), the
  embedding (`embedding.npy`) and `meta.json` live under
  `VED_VOICE_CUSTOM_VOICES_PATH`; delete removes the folder. ved-voice has no users:
  the backend owns who may enrol, list, use and delete a voice.
- **Torch is the `cloning` extra**, from the CPU index on Linux. CI and `uv run
  pytest` do not install it; tests use `FakeConverter`. The OpenVoice source files
  are fetched at build time and put on `sys.path` by `OpenVoiceConverter`.
- **Uploads**: 10 MB, 60 s, container sniffed from magic bytes. A custom voice
  sample must also be at least 10 s. Decoding is `audio.decode_audio` (PyAV).
- **Memory.** Idle with every engine and Whisper loaded is about 0.9 GB, about 1.3 GB
  after a round of speech, and about 1.8 GB once the first custom voice loads torch
  (the converter loads lazily). `MALLOC_ARENA_MAX=2` in the Dockerfile saves about
  0.5 GB. Compose caps the container at 2304m; `VED_VOICE_CLONING=false` drops custom
  voices if the host needs the memory back.
- Never write code comments; names carry the meaning.

## Commands

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest
docker build -t ved-voice apps/voice     # downloads about 1.3 GB of models
```
