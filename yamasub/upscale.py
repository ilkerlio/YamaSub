"""AI ile büyütme. Modeller küçük ONNX dosyalarıdır, programla gelir ve bilgisayarda çalışır.

Mac'te CoreML üzerinden ekran kartını veya Neural Engine'i kullanır. Hangi ayarın hızlı olduğu bilgisayara göre
değiştiği için ilk seferde hepsi gerçek bir kareyle denenir, sonucu doğru olanların en hızlısı seçilip hatırlanır.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import numpy as np

MODEL_DIR = Path(__file__).parent / "modeller"


@dataclass(frozen=True)
class Kind:
    label: str
    files: dict[int, str]  # büyütme katı -> dosya
    rgb: bool  # False ise yalnızca parlaklık büyütülür, renk düzlemleri klasik yöntemle
    curve: str = ""  # renk düzeltme eğrisi


KINDS = {
    "clean": Kind("Temizle ve netleştir (Real-ESRGAN)",
                  {2: "realesr-animevideov3-x2.onnx", 4: "realesr-animevideov3-x4.onnx"}, True,
                  "realesr-animevideov3.cube"),
    "faithful": Kind("Hızlı, aslına sadık (ArtCNN)", {2: "artcnn-c4f32-dn-x2.onnx"}, False),
}


def factor(kind: Kind, ratio: float) -> int:
    """İstenen büyütmeye yeten en küçük kat, kalan fark sonradan küçültülür."""
    return next((f for f in sorted(kind.files) if f >= ratio), max(kind.files))


def _engines(safe: bool) -> Iterator[tuple[str, list]]:
    import onnxruntime as ort

    have = [] if safe else ort.get_available_providers()
    if "CoreMLExecutionProvider" in have:
        for form, units in (("MLProgram", "ALL"), ("NeuralNetwork", "ALL"), ("MLProgram", "CPUAndGPU")):
            options = {"ModelFormat": form, "MLComputeUnits": units, "RequireStaticInputShapes": "1"}
            yield f"CoreML {form} {units}", [("CoreMLExecutionProvider", options), "CPUExecutionProvider"]
    for name in ("CUDAExecutionProvider", "DmlExecutionProvider", "WebGpuExecutionProvider"):
        if name in have:
            yield name.removesuffix("ExecutionProvider"), [name, "CPUExecutionProvider"]


def _session(file: Path, shape: tuple[int, ...], providers: list):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.log_severity_level = 3
    options.intra_op_num_threads = os.cpu_count() or 1
    options.add_free_dimension_override_by_name("H", shape[2])  # CoreML sabit boyutla çok daha hızlı
    options.add_free_dimension_override_by_name("W", shape[3])
    return ort.InferenceSession(str(file), options, providers=providers)


def _metal_available() -> bool:
    """Grafik oturumu olmayan Mac'lerde CoreML denemesi süreci düşürebiliyor."""
    import ctypes
    import sys

    if sys.platform != "darwin":
        return True
    try:
        device = ctypes.CDLL("/System/Library/Frameworks/Metal.framework/Metal").MTLCreateSystemDefaultDevice
        device.restype = ctypes.c_void_p
        return bool(device())
    except (OSError, AttributeError):
        return False


class Upscaler:
    """Kareleri büyütür.

    sample: hız denemesinde kullanılacak gerçek kare, (1, kanal, yükseklik, genişlik) uint8.
    memory: bu bilgisayarda hangi yöntemin hızlı çıktığının saklandığı dosya.
    """

    def __init__(self, kind: Kind, scale: int, sample: np.ndarray, safe: bool = False,
                 progress: Callable[[str], None] = lambda text: None, memory: Path | None = None):
        file = MODEL_DIR / kind.files[scale]
        known, key = {}, f"{file.stem} {sample.shape[3]}x{sample.shape[2]}"
        with suppress(OSError, ValueError, AttributeError):
            known = json.loads(memory.read_text(encoding="utf-8"))
        cpu = _session(file, sample.shape, ["CPUExecutionProvider"])
        started = time.perf_counter()
        truth = cpu.run(None, {"raw": sample})[0].astype(np.int16)
        self.session, self.engine, self.seconds = cpu, "işlemci", time.perf_counter() - started
        metal = _metal_available()
        for name, providers in _engines(safe or not metal):
            if known.get(key, name) != name:
                continue
            progress(f"En hızlı yöntem aranıyor: {name}")
            try:
                session = _session(file, sample.shape, providers)
                session.run(None, {"raw": sample})  # ilk çalıştırma modeli derler
                started = time.perf_counter()
                for _ in range(2):
                    out = session.run(None, {"raw": sample})[0]
                seconds = (time.perf_counter() - started) / 2
            except Exception:  # sürücüye göre değişen hatalar, sıradaki yöntem denenir
                continue
            if np.abs(out - truth).mean() < 2 and seconds < self.seconds:
                self.session, self.engine, self.seconds = session, name, seconds
        if memory and not safe and (metal or self.engine != "işlemci"):
            with suppress(OSError):
                memory.parent.mkdir(parents=True, exist_ok=True)
                memory.write_text(json.dumps({**known, key: self.engine}, ensure_ascii=False), encoding="utf-8")

    def __call__(self, image: np.ndarray) -> np.ndarray:
        return self.session.run(None, {"raw": image})[0]


class Repeats:
    """Animede kareler çoğunlukla 2-3 kez tekrar eder. Aynı kareyi yeniden büyütmek yerine önceki sonuç kullanılır."""

    def __init__(self, block: int = 16, limit: float = 2.0):
        self.block, self.limit = block, limit
        self.last: np.ndarray | None = None

    def same(self, luma: np.ndarray) -> bool:
        """Hiçbir 16x16 bölgenin ortalama farkı sınırı aşmıyorsa kare aynıdır. Ağız oynaması gibi küçük hareketler aşar."""
        b = self.block
        h, w = luma.shape[0] // b * b, luma.shape[1] // b * b
        now = luma[:h, :w].astype(np.int16)
        if self.last is not None and self.last.shape == now.shape:
            diff = np.abs(now - self.last).reshape(h // b, b, w // b, b).mean((1, 3))
            if diff.max(initial=0) < self.limit:
                return True
        self.last = now
        return False
