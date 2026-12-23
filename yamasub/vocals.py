"""Konuşmayı ve şarkı sesini arka plan müziğinden ayırır.

Deezer'ın Spleeter modelinin ses ağı kullanılır. Model 44,1 kHz için eğitildi, burada 16 kHz sesle çalışır:
1485 noktalık FFT aynı frekans adımını verdiği için yeniden örneklemeye gerek kalmaz.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from .subs import Cancelled
from .voices import session

_FFT, _HOP = 1485, 371
_FRAMES, _BINS = 512, 1024  # modelin tek seferde gördüğü pencere ve frekans sayısı
_SCALE = 4096 / _FFT


def isolate(audio: np.ndarray, progress: Callable[[int], None] = lambda p: None,
            cancelled: Callable[[], bool] = lambda: False) -> np.ndarray:
    """Yalnızca insan sesini içeren, aynı uzunlukta bir kayıt döner."""
    model = session("vokal-spleeter.onnx")
    window = np.hanning(_FFT + 1)[:-1].astype(np.float32)
    x = np.pad(audio.astype(np.float32), (_FFT, _FFT + _FRAMES * _HOP))
    out, weight = np.zeros(len(x), np.float32), np.zeros(len(x), np.float32)
    block = (_FRAMES - 1) * _HOP + _FFT
    total = 1 + (len(audio) + _FFT) // _HOP
    for first in range(0, total, _FRAMES):
        if cancelled():
            raise Cancelled()
        at = first * _HOP
        frames = np.lib.stride_tricks.sliding_window_view(x[at:at + block], _FFT)[::_HOP]
        spectrum = np.fft.rfft(frames * window, axis=1)
        loud = np.zeros((_FRAMES, _BINS), np.float32)
        loud[:, :spectrum.shape[1]] = np.abs(spectrum) * _SCALE
        stereo = np.broadcast_to(loud, (2, 1, _FRAMES, _BINS))  # model iki kanal bekliyor
        voice = model.run(None, {"x": np.ascontiguousarray(stereo)})[0][:, 0].mean(0)
        mask = np.clip(voice / (loud + 1e-8), 0, 1)[:, :spectrum.shape[1]]
        parts = np.fft.irfft(spectrum * mask, n=_FFT, axis=1).astype(np.float32) * window
        for i, part in enumerate(parts):
            out[at + i * _HOP:at + i * _HOP + _FFT] += part
            weight[at + i * _HOP:at + i * _HOP + _FFT] += window ** 2
        progress(min(100, 100 * (first + _FRAMES) // total))
    return (out / np.maximum(weight, 1e-3))[_FFT:_FFT + len(audio)]
