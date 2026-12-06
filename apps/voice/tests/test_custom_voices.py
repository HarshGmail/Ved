import io
import uuid
import wave

import numpy as np
import pytest

from fakes import (
    HINDI_SENTENCE,
    TELUGU_SENTENCE,
    FakeConverter,
    FakeRecognizer,
    FakeSynthesizer,
    client_for,
    cloned_voices_for,
)
from ved_voice.audio import wav_bytes
from ved_voice.custom_voices import (
    CUSTOM_PREFIX,
    EMBEDDING_FILE,
    SAMPLE_FILE,
    parse_voice_id,
)

SAMPLE_RATE = 16000
RECORDING_SECONDS = 12
TONE_LEVEL = 0.25
BASE_LEVEL = 0.5
LEVEL_TOLERANCE = 0.02


def recording(seconds: float) -> bytes:
    samples = np.full(round(seconds * SAMPLE_RATE), TONE_LEVEL, dtype=np.float32)
    return wav_bytes(samples, SAMPLE_RATE)


@pytest.fixture
def converter() -> FakeConverter:
    return FakeConverter()


@pytest.fixture
def custom_root(tmp_path):
    return tmp_path / "custom"


@pytest.fixture
def cloning_client(synthesizer: FakeSynthesizer, converter, custom_root):
    cloned = cloned_voices_for(synthesizer, converter, custom_root)
    return client_for(synthesizer, FakeRecognizer(), cloned)


def enrol(client, voice_id: str, audio: bytes, gender: str = "male"):
    return client.put(
        f"/custom-voices/{voice_id}",
        files={"audio": ("sample.wav", audio, "audio/wav")},
        data={"gender": gender},
    )


def test_status_reports_cloning_when_it_is_configured(cloning_client) -> None:
    assert cloning_client.get("/status").json()["cloning"] is True


def test_a_sample_is_stored_with_its_embedding(
    cloning_client, converter, custom_root
) -> None:
    voice_id = str(uuid.uuid4())

    response = enrol(cloning_client, voice_id, recording(RECORDING_SECONDS))

    assert response.status_code == 200
    assert response.json() == {"id": voice_id, "duration_seconds": RECORDING_SECONDS}
    assert (custom_root / voice_id / SAMPLE_FILE).is_file()
    assert (custom_root / voice_id / EMBEDDING_FILE).is_file()
    assert len(converter.embedded) == 1


def test_the_stored_sample_is_a_mono_wav(cloning_client, custom_root) -> None:
    voice_id = str(uuid.uuid4())
    enrol(cloning_client, voice_id, recording(RECORDING_SECONDS))

    with wave.open(str(custom_root / voice_id / SAMPLE_FILE), "rb") as reader:
        assert reader.getnchannels() == 1
        assert reader.getframerate() == 22050


def test_a_sample_shorter_than_ten_seconds_is_rejected(
    cloning_client, custom_root
) -> None:
    voice_id = str(uuid.uuid4())

    response = enrol(cloning_client, voice_id, recording(5))

    assert response.status_code == 422
    assert "10 seconds" in response.json()["detail"]
    assert not (custom_root / voice_id).exists()


def test_a_sample_longer_than_sixty_seconds_is_rejected(
    cloning_client, custom_root
) -> None:
    voice_id = str(uuid.uuid4())

    response = enrol(cloning_client, voice_id, recording(61))

    assert response.status_code == 413
    assert "60 seconds" in response.json()["detail"]
    assert not (custom_root / voice_id).exists()


def test_a_sample_that_is_not_audio_is_rejected(cloning_client) -> None:
    response = enrol(cloning_client, str(uuid.uuid4()), b"plain text, not audio")

    assert response.status_code == 415


def test_a_corrupt_recording_is_a_client_error(cloning_client) -> None:
    corrupt = b"RIFF\x00\x00\x00\x00WAVE" + b"\x01" * 200

    response = enrol(cloning_client, str(uuid.uuid4()), corrupt)

    assert response.status_code == 422


def test_an_empty_upload_is_rejected(cloning_client) -> None:
    assert enrol(cloning_client, str(uuid.uuid4()), b"").status_code == 422


def test_a_voice_id_must_be_a_uuid(cloning_client, custom_root) -> None:
    response = enrol(cloning_client, "not-a-uuid", recording(RECORDING_SECONDS))

    assert response.status_code == 400
    assert list(custom_root.iterdir()) == []


def test_gender_must_be_male_or_female(cloning_client) -> None:
    response = enrol(
        cloning_client, str(uuid.uuid4()), recording(RECORDING_SECONDS), "robot"
    )

    assert response.status_code == 400


def test_enrolment_is_unavailable_without_cloning(client) -> None:
    response = enrol(client, str(uuid.uuid4()), recording(RECORDING_SECONDS))

    assert response.status_code == 503


def test_speaking_with_a_custom_voice_converts_the_base_voice(
    cloning_client, synthesizer, converter
) -> None:
    voice_id = str(uuid.uuid4())
    enrol(cloning_client, voice_id, recording(RECORDING_SECONDS))

    response = cloning_client.post(
        "/speak", json={"text": "Hello there.", "voice": f"{CUSTOM_PREFIX}{voice_id}"}
    )

    assert response.status_code == 200
    with wave.open(io.BytesIO(response.content), "rb") as reader:
        assert reader.getframerate() == 24000
    [(source, target)] = converter.converted
    assert source == pytest.approx(BASE_LEVEL, abs=LEVEL_TOLERANCE)
    assert target == pytest.approx(TONE_LEVEL, abs=LEVEL_TOLERANCE)
    assert ("Hello there.", "bm_george", 1.0) in synthesizer.calls


@pytest.mark.parametrize(
    ("gender", "sentence", "base_voice"),
    [
        ("male", "Hello there.", "bm_george"),
        ("female", "Hello there.", "bf_emma"),
        ("male", TELUGU_SENTENCE, "te_rasa_male"),
        ("female", TELUGU_SENTENCE, "te_rasa_female"),
        ("female", HINDI_SENTENCE, "hf_alpha"),
        ("male", HINDI_SENTENCE, "bm_george"),
    ],
)
def test_the_base_voice_follows_the_script_and_gender(
    cloning_client, synthesizer, gender, sentence, base_voice
) -> None:
    voice_id = str(uuid.uuid4())
    enrol(cloning_client, voice_id, recording(RECORDING_SECONDS), gender)
    synthesizer.calls.clear()

    cloning_client.post(
        "/speak", json={"text": sentence, "voice": f"{CUSTOM_PREFIX}{voice_id}"}
    )

    assert synthesizer.calls[-1][1] == base_voice


def test_the_base_voice_embedding_is_computed_once(cloning_client, converter) -> None:
    voice_id = str(uuid.uuid4())
    enrol(cloning_client, voice_id, recording(RECORDING_SECONDS))
    body = {"text": "One. Two. Three.", "voice": f"{CUSTOM_PREFIX}{voice_id}"}

    cloning_client.post("/speak", json=body)
    cloning_client.post("/speak", json=body)

    assert len(converter.embedded) == 2


def test_an_unknown_custom_voice_is_not_found(cloning_client, synthesizer) -> None:
    response = cloning_client.post(
        "/speak",
        json={"text": "Hi.", "voice": f"{CUSTOM_PREFIX}{uuid.uuid4()}"},
    )

    assert response.status_code == 404
    assert synthesizer.calls == []


def test_a_malformed_custom_voice_id_is_not_found(cloning_client) -> None:
    response = cloning_client.post(
        "/speak", json={"text": "Hi.", "voice": f"{CUSTOM_PREFIX}../../etc"}
    )

    assert response.status_code == 404


def test_custom_voices_are_not_found_without_cloning(client) -> None:
    response = client.post(
        "/speak", json={"text": "Hi.", "voice": f"{CUSTOM_PREFIX}{uuid.uuid4()}"}
    )

    assert response.status_code == 404


def test_deleting_a_voice_removes_its_sample_and_embedding(
    cloning_client, custom_root
) -> None:
    voice_id = str(uuid.uuid4())
    enrol(cloning_client, voice_id, recording(RECORDING_SECONDS))

    response = cloning_client.delete(f"/custom-voices/{voice_id}")

    assert response.status_code == 204
    assert not (custom_root / voice_id).exists()
    speak = cloning_client.post(
        "/speak", json={"text": "Hi.", "voice": f"{CUSTOM_PREFIX}{voice_id}"}
    )
    assert speak.status_code == 404


def test_deleting_a_missing_voice_is_not_an_error(cloning_client) -> None:
    assert cloning_client.delete(f"/custom-voices/{uuid.uuid4()}").status_code == 204


def test_deleting_with_a_bad_id_is_rejected(cloning_client) -> None:
    assert cloning_client.delete("/custom-voices/not-a-uuid").status_code == 400


def test_custom_voices_are_not_listed_by_the_voice_service(cloning_client) -> None:
    enrol(cloning_client, str(uuid.uuid4()), recording(RECORDING_SECONDS))

    listed = {voice["id"] for voice in cloning_client.get("/voices").json()}

    assert not any(voice_id.startswith(CUSTOM_PREFIX) for voice_id in listed)


def test_voice_ids_are_parsed_to_canonical_uuids() -> None:
    voice_id = uuid.uuid4()

    assert parse_voice_id(f"{CUSTOM_PREFIX}{str(voice_id).upper()}") == str(voice_id)
    assert parse_voice_id("bm_george") is None
    assert parse_voice_id(f"{CUSTOM_PREFIX}nope") is None
