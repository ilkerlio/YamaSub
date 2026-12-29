"""Ses çözümleme: nerede konuşuluyor ve konuşan kişi nerede değişiyor?

İki küçük model kullanılır, ikisi de programla gelir ve bilgisayarda çalışır:
- pyannote segmentation-3.0 konuşma olan yerleri bulur. Whisper'ın kendi algılayıcısı yüksek müziğin altındaki
  konuşmaları atlıyordu, bu model müziğin altında da buluyor.
- CAM++ iki repliğin aynı kişiden gelip gelmediğini sesin rengine bakarak söyler.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .subs import Cancelled

RATE = 16000
MODEL_DIR = Path(__file__).parent / "modeller"
STEP = 270 / RATE  # modelin bir karesi, saniye
_OFFSET = 495 / RATE  # ilk karenin ortası
_WINDOW, _HOP = 10 * RATE, 5 * RATE
# Modelin 7 sınıfı: sessizlik, tek tek üç kişi, ikişerli üst üste konuşma
_SPEAKERS = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [1, 0, 1], [0, 1, 1]], np.float32)

SAME, UNSURE, DIFFERENT = "aynı", "belirsiz", "farklı"
VOICE_MIN = int(0.3 * RATE)  # daha kısa sesin rengi ölçülemez

# Karar sınırları, 288 repliklik bir denemeden: kısa olan repliğin süresi (sn) -> puan.
# Alt sınırın altında aynı kişinin replik çiftlerinin yaklaşık %5'i, üst sınırın üstünde farklı kişilerin %6'sı kalır.
_LENGTHS = (0.4, 0.6, 0.8, 1.05, 1.4, 2.0)
_LOW = (-0.50, -0.05, 0.12, 0.33, 0.42, 0.58)
_HIGH = (0.75, 0.85, 1.00, 1.00, 1.05, 1.15)
_USUAL = (0.21, 0.13, 15)  # az replik varsa: iki yabancı sesin benzerliği (ortalama, sapma) ve bu bilginin ağırlığı


@lru_cache(maxsize=3)
def session(name: str):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.log_severity_level = 3
    options.intra_op_num_threads = os.cpu_count() or 1
    return ort.InferenceSession(str(MODEL_DIR / name), options, providers=["CPUExecutionProvider"])


@dataclass
class Activity:
    speech: np.ndarray  # kare başına konuşma olasılığı
    changes: list[float]  # modelin kişi değişti dediği anlar, saniye

    def level(self, start: float, end: float) -> float:
        """Aralıkta konuşma olan karelerin oranı."""
        part = self.speech[int(start / STEP):max(int(start / STEP) + 1, int(end / STEP))]
        return float((part > 0.5).mean()) if len(part) else 0.0

    def regions(self, on: float = 0.5, off: float = 0.35, least: float = 0.15, join: float = 0.2) -> list[tuple[float, float]]:
        """Konuşma aralıkları. Kısa kesintiler birleştirilir, çok kısa parçalar atılır."""
        out: list[list[float]] = []
        start = None
        for i, p in enumerate(np.append(self.speech, [0.0])):
            if start is None and p >= on:
                start = i
            elif start is not None and p < off:
                a, b = start * STEP, i * STEP
                if out and a - out[-1][1] < join:
                    out[-1][1] = b
                else:
                    out.append([a, b])
                start = None
        return [(a, b) for a, b in out if b - a >= least]


def listen(audio: np.ndarray, progress: Callable[[int], None] = lambda p: None,
           cancelled: Callable[[], bool] = lambda: False) -> Activity:
    """Sesi 10 saniyelik, yarı yarıya örtüşen pencerelerle tarar."""
    model = session("konusma-pyannote-3.0.onnx")
    count = max(0, -(-(len(audio) - _WINDOW) // _HOP)) + 1
    padded = np.pad(audio, (0, max(0, _WINDOW + (count - 1) * _HOP - len(audio)))).astype(np.float32)
    frames = int(len(padded) / 270) + 2
    total, weight = np.zeros(frames), np.zeros(frames)
    changes: list[float] = []
    for n in range(count):
        if cancelled():
            raise Cancelled()
        start = n * _HOP
        scores = np.exp(model.run(None, {"x": padded[None, None, start:start + _WINDOW]})[0][0])
        scores /= scores.sum(1, keepdims=True)
        shape = np.hanning(len(scores) + 2)[1:-1]
        at = round((start / RATE + _OFFSET) / STEP)
        total[at:at + len(scores)] += (1 - scores[:, 0]) * shape
        weight[at:at + len(scores)] += shape
        low = 0.0 if n == 0 else 2.5
        high = 10.0 if n == count - 1 else 7.5
        changes += [start / RATE + t for t in _turns(scores @ _SPEAKERS) if low <= t < high]
        progress(100 * (n + 1) // count)
    speech = total / np.maximum(weight, 1e-6)
    return Activity(speech[:int(len(audio) / 270) + 1], changes)


def _turns(tracks: np.ndarray, hold: int = 12) -> list[float]:
    """Pencere içinde baskın kişinin değiştiği anlar. Yeni kişi en az hold kare (0,2 sn) sürmeli."""
    out, current, since = [], -1, 0
    best, loud = tracks.argmax(1), tracks.max(1) > 0.5
    for i, (who, on) in enumerate(zip(best, loud)):
        if not on:
            since = 0
            continue
        if who == current:
            since = 0
            continue
        since += 1
        if since >= hold:
            if current >= 0:
                out.append((i - since + 1) * STEP + _OFFSET)
            current, since = who, 0
    return out


# --- ses rengi ---

@lru_cache(maxsize=1)
def _mel() -> np.ndarray:
    """Kaldi'nin 80 kanallı mel süzgeci, 20-8000 Hz."""
    def mel(f):
        return 1127.0 * np.log(1.0 + np.asarray(f) / 700.0)
    edges = np.linspace(mel(20.0), mel(8000.0), 82)
    points = mel(np.arange(257) * RATE / 512)
    left, center, right = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    bank = np.maximum(0, np.minimum((points - left) / (center - left), (right - points) / (right - center)))
    bank[:, 256] = 0
    return bank.astype(np.float32)


def fbank(audio: np.ndarray) -> np.ndarray:
    """Kaldi uyumlu log-mel özellikleri, ortalaması alınmış."""
    count = 1 + (len(audio) - 400) // 160
    x = np.lib.stride_tricks.sliding_window_view(audio, 400)[::160][:count].astype(np.float32)
    x = x - x.mean(1, keepdims=True)
    x = x - 0.97 * np.concatenate([x[:, :1], x[:, :-1]], axis=1)
    x = x * np.hanning(400).astype(np.float32) ** 0.85  # Povey penceresi
    power = np.abs(np.fft.rfft(x, 512)) ** 2
    feats = np.log(np.maximum(power @ _mel().T, np.finfo(np.float32).eps))
    return (feats - feats.mean(0)).astype(np.float32)


def voice(audio: np.ndarray) -> np.ndarray | None:
    """Sesin rengini anlatan birim vektör. Çok kısa seste None."""
    if len(audio) < VOICE_MIN:
        return None
    level = float(np.sqrt(np.mean(audio ** 2)))
    model = session("ses-campplus.onnx")
    v = model.run(None, {model.get_inputs()[0].name: fbank(audio * (0.08 / max(level, 1e-4)))[None]})[0][0]
    return v / max(1e-6, float(np.linalg.norm(v)))


def relations(clips: list[np.ndarray], hints: list[bool], cancelled: Callable[[], bool] = lambda: False) -> list[str]:
    """Art arda gelen her replik çifti için: aynı kişi mi, farklı mı, belirsiz mi?

    Ham benzerlik gürültüye ve süreye göre kayar. Bu yüzden her replik bölümdeki bütün repliklerle karşılaştırılır,
    çiftin benzerliği bu ortalamanın kaç sapma üstünde olduğuyla ölçülür (konuşmacı doğrulamadaki S-norm).
    hints: pencere modeli bu iki repliğin arasında kişi değişimi gördü mü?
    """
    vectors = []
    for clip in clips:
        if cancelled():
            raise Cancelled()
        vectors.append(voice(clip))
    known = [i for i, v in enumerate(vectors) if v is not None]
    if not known:
        return [DIFFERENT if h else UNSURE for h in hints]
    table = np.array([vectors[i] for i in known])
    alike = table @ table.T
    n = len(known) - 1
    mean0, spread0, weight = _USUAL
    others = (alike.sum(1) - 1) / max(1, n)
    mean = (n * others + weight * mean0) / (n + weight)
    variance = np.maximum(0, ((alike ** 2).sum(1) - 1) / max(1, n) - others ** 2)
    spread = np.sqrt((n * variance + weight * spread0 ** 2) / (n + weight))
    place = {k: at for at, k in enumerate(known)}
    out = []
    for i, hint in enumerate(hints):
        a, b = place.get(i), place.get(i + 1)
        if a is None or b is None:
            out.append(DIFFERENT if hint else UNSURE)
            continue
        score = ((alike[a, b] - mean[a]) / spread[a] + (alike[a, b] - mean[b]) / spread[b]) / 2
        length = min(len(clips[i]), len(clips[i + 1])) / RATE
        low, high = np.interp(length, _LENGTHS, _LOW), np.interp(length, _LENGTHS, _HIGH)
        if hint:  # iki model birden değişim görüyor
            low = max(low, (low + high) / 2)
        out.append(DIFFERENT if score < low else SAME if score > high else UNSURE)
    return out
