"""Video dosyasının içindekiler: ses parçası seçimi, sesi okuma, gömülü altyazı."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

import av
import numpy as np
import pysubs2

from .subs import Cancelled, Document, document_from

RATE = 16000  # Whisper'ın beklediği örnekleme hızı
_LANGS = {"ja": {"ja", "jpn", "jp"}, "ko": {"ko", "kor"}, "zh": {"zh", "chi", "zho"}, "en": {"en", "eng"},
          "tr": {"tr", "tur"}}
_TEXT_SUBS = {"ass", "ssa", "subrip", "srt", "mov_text", "webvtt", "text"}


@dataclass
class Track:
    index: int  # dosyadaki akış sırası
    kind: str  # audio | subtitle
    language: str
    title: str
    codec: str

    @property
    def label(self) -> str:
        return " · ".join(x for x in (self.language or "dil belirtilmemiş", self.title, self.codec) if x)


def probe(path: str) -> list[Track]:
    with av.open(path) as box:
        return [Track(s.index, s.type, (s.metadata.get("language") or "").lower().replace("und", ""), s.metadata.get("title") or "",
                      s.codec_context.name if s.codec_context else "")
                for s in box.streams if s.type in ("audio", "subtitle")]


def text_subtitles(tracks: list[Track]) -> list[Track]:
    """Resim tabanlı altyazılar (Blu-ray PGS gibi) metin içermediği için alınmaz."""
    return [t for t in tracks if t.kind == "subtitle" and t.codec in _TEXT_SUBS]


def pick_audio(tracks: list[Track], language: str) -> Track | None:
    """Dublajlı dosyalarda istenen dildeki sesi seçer, bulunamazsa ilk sesi."""
    audio = [t for t in tracks if t.kind == "audio"]
    wanted = _LANGS.get(language, {language})
    return next((t for t in audio if t.language in wanted), audio[0] if audio else None)


def load_audio(path: str, track: Track, progress: Callable[[int, str], None] = lambda *_: None,
               cancelled: Callable[[], bool] = lambda: False) -> np.ndarray:
    """Seçilen sesi 16 kHz tek kanala çevirir."""
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    chunks: list[np.ndarray] = []
    with av.open(path) as box:
        stream = box.streams[track.index]
        total = (box.duration or 0) / av.time_base
        last = -1

        def add(frame) -> None:
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))

        for packet in box.demux(stream):
            if cancelled():
                raise Cancelled()
            try:
                frames = packet.decode()
            except av.error.InvalidDataError:
                continue  # bozuk parça tüm dosyayı engellemesin
            for frame in frames:
                add(frame)
                if total and frame.time and (pct := int(100 * frame.time / total)) != last:
                    last = pct
                    progress(min(pct, 100), "Ses videodan çıkarılıyor…")
        add(None)
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def chapters(path: str) -> tuple[list[tuple[float, float, str]], float]:
    """Videonun bölüm işaretleri (başlangıç, bitiş, ad) ve toplam süre, saniye."""
    with av.open(path) as box:
        total = (box.duration or 0) / av.time_base
        found = box.chapters() if hasattr(box, "chapters") else []
        return [(float(c["start"] * c["time_base"]), float(c["end"] * c["time_base"]),
                 (c.get("metadata") or {}).get("title", "")) for c in found], total


def extract_subtitle(path: str, track: Track) -> Document:
    """Videoya gömülü metin altyazıyı okur."""
    ssa = pysubs2.SSAFile()
    with av.open(path) as box:
        stream = box.streams[track.index]
        is_ass = track.codec in ("ass", "ssa")
        if is_ass and stream.codec_context.extradata:
            header = stream.codec_context.extradata.decode("utf-8", "replace").rstrip("\0")
            ssa = pysubs2.SSAFile.from_string(header, format_="ass")
            ssa.events.clear()
        for packet in box.demux(stream):
            data = bytes(packet)
            if not data or packet.pts is None:
                continue
            start = int(packet.pts * packet.time_base * 1000)
            end = start + int((packet.duration or 0) * packet.time_base * 1000)
            if track.codec == "mov_text":
                data = data[2:2 + int.from_bytes(data[:2], "big")]
            text = data.decode("utf-8", "replace").strip("\0\r\n")
            event = pysubs2.SSAEvent(start=start, end=end)
            if is_ass:
                # ReadOrder, Layer, Style, Name, MarginL, MarginR, MarginV, Effect, Text
                parts = text.split(",", 8)
                if len(parts) < 9:
                    continue
                event.layer, event.style, event.text = int(parts[1] or 0), parts[2], parts[8]
            else:
                event.plaintext = re.sub(r"<[^>]+>", "", text).replace("\r", "")
            ssa.events.append(event)
    ssa.sort()
    return document_from(ssa)
