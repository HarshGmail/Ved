import json
import sys
import threading
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

CONFIG_FILE = "config.json"
CHECKPOINT_FILE = "checkpoint.pth"
EMBEDDING_WINDOW_SECONDS = 10.0
MINIMUM_WINDOW_SECONDS = 1.0
TONE_STRENGTH = 0.3
MAGNITUDE_EPSILON = 1e-6


class OpenVoiceConverter:
    def __init__(self, source_dir: Path, model_dir: Path, *, threads: int) -> None:
        self._source_dir = source_dir
        self._model_dir = model_dir
        self._threads = threads
        self._settings = json.loads(
            (model_dir / CONFIG_FILE).read_text(encoding="utf-8")
        )
        self._data = self._settings["data"]
        self.sample_rate = int(self._data["sampling_rate"])
        self._lock = threading.Lock()
        self._torch = None
        self._model = None

    def embed(self, samples: NDArray[np.float32]) -> NDArray[np.float32]:
        window = round(EMBEDDING_WINDOW_SECONDS * self.sample_rate)
        minimum = round(MINIMUM_WINDOW_SECONDS * self.sample_rate)
        windows = [
            samples[start : start + window]
            for start in range(0, len(samples), window)
            if len(samples) - start >= minimum or start == 0
        ]
        with self._lock:
            torch, model = self._loaded()
            with torch.no_grad():
                embeddings = [
                    model.ref_enc(self._spectrogram(piece).transpose(1, 2))
                    .unsqueeze(-1)
                    .numpy()
                    for piece in windows
                ]
        return np.mean(embeddings, axis=0).astype(np.float32)

    def convert(
        self,
        samples: NDArray[np.float32],
        source: NDArray[np.float32],
        target: NDArray[np.float32],
    ) -> NDArray[np.float32]:
        if len(samples) == 0:
            return samples
        with self._lock:
            torch, model = self._loaded()
            with torch.no_grad():
                spectrogram = self._spectrogram(samples)
                lengths = torch.LongTensor([spectrogram.size(-1)])
                converted = model.voice_conversion(
                    spectrogram,
                    lengths,
                    sid_src=torch.from_numpy(source),
                    sid_tgt=torch.from_numpy(target),
                    tau=TONE_STRENGTH,
                )[0][0, 0]
        return converted.float().numpy().astype(np.float32)

    def _loaded(self):
        if self._model is None:
            import torch

            if str(self._source_dir) not in sys.path:
                sys.path.insert(0, str(self._source_dir))
            from openvoice.models import SynthesizerTrn

            torch.set_num_threads(self._threads)
            model = SynthesizerTrn(
                0,
                self._data["filter_length"] // 2 + 1,
                n_speakers=self._data["n_speakers"],
                **self._settings["model"],
            )
            checkpoint = torch.load(
                self._model_dir / CHECKPOINT_FILE, map_location="cpu", weights_only=True
            )
            model.load_state_dict(checkpoint["model"], strict=False)
            model.eval()
            self._torch = torch
            self._model = model
        return self._torch, self._model

    def _spectrogram(self, samples: NDArray[np.float32]):
        torch = self._torch
        fft_size = self._data["filter_length"]
        hop = self._data["hop_length"]
        padding = (fft_size - hop) // 2
        signal = torch.from_numpy(np.ascontiguousarray(samples)).unsqueeze(0)
        signal = torch.nn.functional.pad(
            signal.unsqueeze(1), (padding, padding), mode="reflect"
        ).squeeze(1)
        transformed = torch.stft(
            signal,
            fft_size,
            hop_length=hop,
            win_length=self._data["win_length"],
            window=torch.hann_window(self._data["win_length"]),
            center=False,
            return_complex=True,
        )
        return torch.sqrt(
            transformed.real.pow(2) + transformed.imag.pow(2) + MAGNITUDE_EPSILON
        )
