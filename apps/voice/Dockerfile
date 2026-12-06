FROM python:3.13-slim-bookworm AS models

ARG KOKORO_RELEASE=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
ARG WHISPER_REPO=https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120
ARG PIPER_REPO=https://huggingface.co/rhasspy/piper-voices/resolve/b9110752e0ab85cfcf6fc4606b9a08df4c5c1c25/te/te_IN
ARG RASA_REPO=https://huggingface.co/sulabhkatiyar/indic-tiny-tts-telugu/resolve/135ea08dcf0ecae4c6df164598e9cc1d3091fbc4
ARG OPENVOICE_SOURCE=https://raw.githubusercontent.com/myshell-ai/OpenVoice/74a1d147b17a8c3092dd5430504bd83ef6c7eb23/openvoice
ARG OPENVOICE_MODEL=https://huggingface.co/myshell-ai/OpenVoiceV2/resolve/f36e7edfe1684461a8343844af60babc2efbb727/converter

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN set -eux; \
    mkdir -p /opt/models/kokoro /opt/models/whisper-small; \
    curl -fsSL --retry 3 -o /opt/models/kokoro/kokoro-v1.0.int8.onnx "$KOKORO_RELEASE/kokoro-v1.0.int8.onnx"; \
    echo "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb  /opt/models/kokoro/kokoro-v1.0.int8.onnx" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/kokoro/voices-v1.0.bin "$KOKORO_RELEASE/voices-v1.0.bin"; \
    echo "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d  /opt/models/kokoro/voices-v1.0.bin" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/whisper-small/config.json "$WHISPER_REPO/config.json"; \
    echo "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828  /opt/models/whisper-small/config.json" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/whisper-small/tokenizer.json "$WHISPER_REPO/tokenizer.json"; \
    echo "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab  /opt/models/whisper-small/tokenizer.json" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/whisper-small/vocabulary.txt "$WHISPER_REPO/vocabulary.txt"; \
    echo "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913  /opt/models/whisper-small/vocabulary.txt" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/whisper-small/model.bin "$WHISPER_REPO/model.bin"; \
    echo "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671  /opt/models/whisper-small/model.bin" | sha256sum -c -

RUN set -eux; \
    mkdir -p /opt/models/piper; \
    curl -fsSL --retry 3 -o /opt/models/piper/te_IN-venkatesh-medium.onnx "$PIPER_REPO/venkatesh/medium/te_IN-venkatesh-medium.onnx"; \
    echo "dfaa5b7833cd48d946f3fe18c9c934aaa4e8590aac6922fddf34783a694c3c87  /opt/models/piper/te_IN-venkatesh-medium.onnx" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/piper/te_IN-venkatesh-medium.onnx.json "$PIPER_REPO/venkatesh/medium/te_IN-venkatesh-medium.onnx.json"; \
    echo "59bad556763d1f24b3434201d7bdee275bb1a70db3e1c65d38e6c3d39b224343  /opt/models/piper/te_IN-venkatesh-medium.onnx.json" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/piper/te_IN-padmavathi-medium.onnx "$PIPER_REPO/padmavathi/medium/te_IN-padmavathi-medium.onnx"; \
    echo "414aa5960d91ceb6e45bbdf8c27fdc71af09f205130d7be4e99470f3c2cfa57d  /opt/models/piper/te_IN-padmavathi-medium.onnx" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/piper/te_IN-padmavathi-medium.onnx.json "$PIPER_REPO/padmavathi/medium/te_IN-padmavathi-medium.onnx.json"; \
    echo "6c86e4ee99d379815f78a75f23cdad62ccf50370062dd915c233d6e22de7109f  /opt/models/piper/te_IN-padmavathi-medium.onnx.json" | sha256sum -c -

COPY rasa-telugu.sha256 /tmp/rasa-telugu.sha256
RUN set -eux; \
    mkdir -p /opt/models/indic-tiny-tts-telugu; \
    cd /opt/models/indic-tiny-tts-telugu; \
    while read -r checksum path; do \
        mkdir -p "$(dirname "$path")"; \
        curl -fsSL --retry 3 -o "$path" "$RASA_REPO/$path"; \
        echo "$checksum  $path" | sha256sum -c -; \
    done < /tmp/rasa-telugu.sha256

RUN set -eux; \
    mkdir -p /opt/models/openvoice-source/openvoice /opt/models/openvoice-v2/converter; \
    for entry in \
        "__init__.py e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855" \
        "attentions.py 6a392057838e6051afc8beed43c2d1279d75de8c8b600552e7232ad930b356c3" \
        "commons.py 046943d265635c3d9c99195562e703564a26300981a7db5b87d4cd3fd180ae0d" \
        "models.py 54f9e8284a0e9a89c75cb3163d2694cf34d90a5d05cfbcbf12ccd4f0b1ba2dc8" \
        "modules.py b2376049141934eb63bb4d905920c486a286bec65f0735b78ba52b2fb54564d0" \
        "transforms.py e6798989a0d75cbec45e7e24e3697e1c4886b3664c6a80a452645ef1d2a93f9c"; do \
        set -- $entry; \
        curl -fsSL --retry 3 -o "/opt/models/openvoice-source/openvoice/$1" "$OPENVOICE_SOURCE/$1"; \
        echo "$2  /opt/models/openvoice-source/openvoice/$1" | sha256sum -c -; \
    done; \
    curl -fsSL --retry 3 -o /opt/models/openvoice-v2/converter/config.json "$OPENVOICE_MODEL/config.json"; \
    echo "9dfff60350b8c63f2c664efd92a61b2516efb22671466960f0e5dfebd881fa47  /opt/models/openvoice-v2/converter/config.json" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /opt/models/openvoice-v2/converter/checkpoint.pth "$OPENVOICE_MODEL/checkpoint.pth"; \
    echo "9652c27e92b6b2a91632590ac9962ef7ae2b712e5c5b7f4c34ec55ee2b37ab9e  /opt/models/openvoice-v2/converter/checkpoint.pth" | sha256sum -c -

FROM python:3.13-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    HF_HUB_OFFLINE=1 \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev --extra cloning

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra cloning

COPY --from=models /opt/models /opt/models

RUN useradd --create-home --uid 1000 ved \
    && mkdir -p /data/custom-voices \
    && chown -R ved:ved /data
USER ved

EXPOSE 8300

CMD ["uvicorn", "ved_voice.server:app", "--host", "0.0.0.0", "--port", "8300"]
