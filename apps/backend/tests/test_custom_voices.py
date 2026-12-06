import json
import os
import uuid

import httpx2
import pytest
from sqlalchemy import func, select
from ved_db import CustomVoice, User

from ved_backend.custom_voices import (
    CUSTOM_VOICE_LIMIT,
    CUSTOM_VOICE_PREFIX,
    CustomVoiceNameTakenError,
    CustomVoiceStore,
)
from ved_backend.main import app
from ved_backend.users import current_user
from ved_backend.voice import MAX_AUDIO_BYTES, VoiceClient

pytestmark = pytest.mark.skipif(
    not os.environ.get("VED_TEST_DATABASE_URL"),
    reason="Set VED_TEST_DATABASE_URL to run database-backed tests",
)

WAV = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x01\x02\x03"
SAMPLE_SECONDS = 12.5
STATUS_BODY = {
    "stt": True,
    "tts_languages": ["en"],
    "default_voice": "bm_george",
    "default_voices": {"en": "bm_george"},
    "voices": [],
    "cloning": True,
}


class VoiceServiceDouble:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.enrol_status = 200
        self.reachable = True

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if not self.reachable:
            raise httpx2.ConnectError("connection refused", request=request)
        path = request.url.path
        if request.method == "GET" and path == "/status":
            return httpx2.Response(200, json=STATUS_BODY)
        if request.method == "GET" and path == "/voices":
            return httpx2.Response(200, json=[])
        if request.method == "PUT":
            if self.enrol_status != 200:
                return httpx2.Response(
                    self.enrol_status,
                    json={"detail": "Audio is shorter than 10 seconds."},
                )
            return httpx2.Response(
                200,
                json={
                    "id": path.rsplit("/", 1)[-1],
                    "duration_seconds": SAMPLE_SECONDS,
                },
            )
        if request.method == "DELETE":
            return httpx2.Response(204)
        return httpx2.Response(200, content=WAV, headers={"content-type": "audio/wav"})

    def calls(self, method: str, prefix: str) -> list[httpx2.Request]:
        return [
            request
            for request in self.requests
            if request.method == method and request.url.path.startswith(prefix)
        ]


@pytest.fixture
def voice_service():
    return VoiceServiceDouble()


@pytest.fixture
def api(session_factory, user, other_user, voice_service):
    app.state.custom_voices = CustomVoiceStore(session_factory)
    app.state.voice = VoiceClient(
        "http://voice.test:8300", transport=httpx2.MockTransport(voice_service.handle)
    )

    def as_user(person: User) -> httpx2.AsyncClient:
        app.dependency_overrides[current_user] = lambda: person
        return httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://ved.test"
        )

    yield as_user
    app.dependency_overrides.pop(current_user, None)
    app.state.custom_voices = None
    app.state.voice = None


def create_form(name="Dad", gender="male", consent="true", audio=b"RIFFxxxxWAVEdata"):
    data = {"name": name, "gender": gender}
    if consent is not None:
        data["consent"] = consent
    return {"files": {"audio": ("sample.wav", audio, "audio/wav")}, "data": data}


async def stored_voices(session_factory) -> list[CustomVoice]:
    async with session_factory() as session:
        return list(await session.scalars(select(CustomVoice)))


async def create_voice(api, person, **overrides) -> dict:
    response = await api(person).post(
        "/voice/custom-voices", **create_form(**overrides)
    )
    assert response.status_code == 201
    return response.json()


async def test_creating_a_voice_stores_it_for_the_caller(
    api, session_factory, user, voice_service
):
    response = await api(user).post("/voice/custom-voices", **create_form())

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Dad"
    assert body["gender"] == "male"
    assert body["duration_seconds"] == SAMPLE_SECONDS
    [row] = await stored_voices(session_factory)
    assert row.user_id == user.id
    assert str(row.id) == body["id"]
    assert row.consented_at is not None
    [enrol] = voice_service.calls("PUT", "/custom-voices/")
    assert enrol.url.path == f"/custom-voices/{body['id']}"
    assert b'name="gender"' in enrol.content
    assert b"RIFFxxxxWAVEdata" in enrol.content


async def test_consent_is_required(api, session_factory, user, voice_service):
    for consent in (None, "false"):
        response = await api(user).post(
            "/voice/custom-voices", **create_form(consent=consent)
        )
        assert response.status_code == 422
        assert "agreed" in response.json()["detail"]

    assert voice_service.requests == []
    assert await stored_voices(session_factory) == []


@pytest.mark.parametrize("name", ["", "   ", "x" * 41])
async def test_the_name_must_be_one_to_forty_characters(api, user, voice_service, name):
    response = await api(user).post("/voice/custom-voices", **create_form(name=name))

    assert response.status_code == 422
    assert voice_service.requests == []


async def test_the_gender_must_be_male_or_female(api, user, voice_service):
    response = await api(user).post(
        "/voice/custom-voices", **create_form(gender="robot")
    )

    assert response.status_code == 422
    assert voice_service.requests == []


async def test_a_sample_over_the_size_limit_is_rejected_before_the_service(
    api, user, voice_service
):
    oversized = b"x" * (MAX_AUDIO_BYTES + 1)

    response = await api(user).post(
        "/voice/custom-voices", **create_form(audio=oversized)
    )

    assert response.status_code == 413
    assert "10 MB" in response.json()["detail"]
    assert voice_service.requests == []


async def test_a_name_is_unique_per_person(
    api, session_factory, user, other_user, voice_service
):
    await create_voice(api, user)
    voice_service.requests.clear()

    again = await api(user).post("/voice/custom-voices", **create_form())
    hers = await api(other_user).post("/voice/custom-voices", **create_form())

    assert again.status_code == 409
    assert hers.status_code == 201
    assert len(voice_service.calls("PUT", "/custom-voices/")) == 1


async def test_a_person_can_only_have_a_limited_number_of_voices(
    api, user, voice_service
):
    for index in range(CUSTOM_VOICE_LIMIT):
        await create_voice(api, user, name=f"Voice {index}")

    response = await api(user).post("/voice/custom-voices", **create_form())

    assert response.status_code == 409


async def test_a_service_rejection_keeps_its_status_and_stores_nothing(
    api, session_factory, user, voice_service
):
    voice_service.enrol_status = 422

    response = await api(user).post("/voice/custom-voices", **create_form())

    assert response.status_code == 422
    assert "10 seconds" in response.json()["detail"]
    assert await stored_voices(session_factory) == []


async def test_an_unreachable_service_is_unavailable(
    api, session_factory, user, voice_service
):
    voice_service.reachable = False

    response = await api(user).post("/voice/custom-voices", **create_form())

    assert response.status_code == 503
    assert await stored_voices(session_factory) == []


async def test_a_lost_race_on_the_name_removes_the_uploaded_sample(
    api, session_factory, user, voice_service
):
    class RacingStore(CustomVoiceStore):
        async def check_can_add(self, user_id, name):
            return None

        async def create(self, *args, **kwargs):
            raise CustomVoiceNameTakenError("Dad")

    app.state.custom_voices = RacingStore(session_factory)

    with pytest.raises(CustomVoiceNameTakenError):
        await api(user).post("/voice/custom-voices", **create_form())

    [enrol] = voice_service.calls("PUT", "/custom-voices/")
    [removal] = voice_service.calls("DELETE", "/custom-voices/")
    assert removal.url.path == enrol.url.path


async def test_voices_list_only_the_callers_own(api, user, other_user):
    mine = await create_voice(api, user, name="Dad")
    await create_voice(api, other_user, name="Mum")

    response = await api(user).get("/voice/custom-voices")

    assert [voice["id"] for voice in response.json()] == [mine["id"]]


async def test_status_and_voice_list_include_only_own_custom_voices(
    api, user, other_user
):
    mine = await create_voice(api, user, name="Dad")
    hers = await create_voice(api, other_user, name="Mum")

    status = (await api(user).get("/voice/status")).json()
    voices = (await api(user).get("/voice/voices")).json()

    for listed in (status["voices"], voices):
        ids = [voice["id"] for voice in listed]
        assert ids == [f"{CUSTOM_VOICE_PREFIX}{mine['id']}"]
        assert f"{CUSTOM_VOICE_PREFIX}{hers['id']}" not in ids
        assert listed[0]["custom"] is True
        assert listed[0]["label"] == "Dad (your voice)"


async def test_speaking_with_an_own_custom_voice_forwards_the_canonical_id(
    api, user, voice_service
):
    mine = await create_voice(api, user)

    response = await api(user).post(
        "/voice/speak",
        json={"text": "Hello.", "voice": f"{CUSTOM_VOICE_PREFIX}{mine['id'].upper()}"},
    )

    assert response.status_code == 200
    assert response.content == WAV
    [speak] = voice_service.calls("POST", "/speak")
    assert json.loads(speak.content)["voice"] == f"{CUSTOM_VOICE_PREFIX}{mine['id']}"


async def test_speaking_with_someone_elses_voice_never_reaches_the_service(
    api, user, other_user, voice_service
):
    hers = await create_voice(api, other_user)

    response = await api(user).post(
        "/voice/speak",
        json={"text": "Hello.", "voice": f"{CUSTOM_VOICE_PREFIX}{hers['id']}"},
    )

    assert response.status_code == 404
    assert voice_service.calls("POST", "/speak") == []


@pytest.mark.parametrize("voice", ["custom:", "custom:nope", f"custom:{uuid.uuid4()}"])
async def test_speaking_with_an_unknown_custom_voice_is_not_found(
    api, user, voice_service, voice
):
    response = await api(user).post(
        "/voice/speak", json={"text": "Hello.", "voice": voice}
    )

    assert response.status_code == 404
    assert voice_service.calls("POST", "/speak") == []


async def test_stock_voices_pass_through_unchanged(api, user, voice_service):
    await api(user).post(
        "/voice/speak", json={"text": "Hello.", "voice": "te_rasa_male"}
    )

    [speak] = voice_service.calls("POST", "/speak")
    assert json.loads(speak.content)["voice"] == "te_rasa_male"


async def test_deleting_a_voice_removes_the_row_and_the_sample(
    api, session_factory, user, voice_service
):
    mine = await create_voice(api, user)

    response = await api(user).delete(f"/voice/custom-voices/{mine['id']}")

    assert response.status_code == 204
    assert await stored_voices(session_factory) == []
    [removal] = voice_service.calls("DELETE", "/custom-voices/")
    assert removal.url.path == f"/custom-voices/{mine['id']}"


async def test_deleting_someone_elses_voice_is_not_found(
    api, session_factory, user, other_user, voice_service
):
    hers = await create_voice(api, other_user)

    response = await api(user).delete(f"/voice/custom-voices/{hers['id']}")

    assert response.status_code == 404
    assert voice_service.calls("DELETE", "/custom-voices/") == []
    assert len(await stored_voices(session_factory)) == 1


async def test_a_voice_stays_when_its_sample_could_not_be_deleted(
    api, session_factory, user, voice_service
):
    mine = await create_voice(api, user)
    voice_service.reachable = False

    response = await api(user).delete(f"/voice/custom-voices/{mine['id']}")

    assert response.status_code == 503
    assert len(await stored_voices(session_factory)) == 1


async def test_the_database_enforces_unique_names_and_cascades(
    api, session_factory, user
):
    await create_voice(api, user)

    async with session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(CustomVoice))
        assert count == 1
        await session.delete(await session.get(User, user.id))
        await session.commit()
        remaining = await session.scalar(select(func.count()).select_from(CustomVoice))
        assert remaining == 0
