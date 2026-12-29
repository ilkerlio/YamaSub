"""Çeviri kontrolleri, ses benzerliği ve yakın plan zamanlama araçları."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import av
import numpy as np

from . import media, voices
from .subs import Cancelled, Cue, dialog
from .terms import MANUAL, MIXED, WEAK, contains

PENALTIES = {
    "bos": 100,
    "terim": 30,
    "kisi": 30,
    "dil": 45,
    "saygi": 15,
    "ingilizce": 20,
    "hiz": 10,
    "uzun": 10,
    "zaman": 20,
}
STEP_MS = 10


def review(cues, terms, issues):
    """Denetim puanı bir olasılık veya çeviri doğruluğu ölçümü değildir."""
    reasons = [[] for c in cues]
    scores = [100 if c.target.strip() else None for c in cues]
    for item in issues:
        reasons[item.row].append(item.text)
        if scores[item.row] is not None:
            scores[item.row] = max(0, scores[item.row] - PENALTIES.get(item.code, 10))
    used = set()
    supported = set()
    for i, cue in enumerate(cues):
        if cue.song:
            continue
        for term in terms:
            if not term.chosen or not contains(cue.source, term.source):
                continue
            used.add(term.source)
            backed = term.evidence(term.chosen) > 0
            if backed:
                supported.add(term.source)
            if scores[i] is None or term.status == MANUAL:
                continue
            if not backed or term.status in (WEAK, MIXED):
                reason = term.status if backed else "Türkçe kaynak yok"
                reasons[i].append(f"{term.chosen} · {reason}")
                scores[i] = max(0, scores[i] - (10 if backed else 15))
    return scores, reasons, (len(supported), len(used))


def memory(cues, row):
    """Aynı konuşmacının aynı cümlesi için insanın seçebileceği mevcut karşılıklar."""
    if not 0 <= row < len(cues):
        return {}
    c = cues[row]
    group = defaultdict(list)
    key = " ".join(c.source.split())
    if not key or c.song:
        return {}
    for n, other in enumerate(cues):
        if n == row or other.song or other.speaker != c.speaker:
            continue
        if " ".join(other.source.split()) == key and other.target.strip():
            group[other.target].append(n)
    return dict(group)


def style_notes(extra, profiles):
    if not profiles:
        return extra
    return (
        extra + "\nSatırdaki character ve tone değerlerini çeviriye yansıt, isimleri başa ekleme. "
        "Karakterlerin konuşma biçimleri:\n" + "\n".join(f"{k}: {v}" for k, v in profiles.items() if v)
    )


def waveform(audio):
    if not len(audio):
        return np.zeros(0, np.float32)
    step = media.RATE * STEP_MS // 1000
    return np.maximum.reduceat(np.abs(audio), np.arange(0, len(audio), step))


def read_audio(path, track_number, language, progress, cancelled):
    tracks = media.probe(path)
    audio = [track for track in tracks if track.kind == "audio"]
    track = audio[track_number] if 0 <= track_number < len(audio) else media.pick_audio(tracks, language)
    if track is None:
        raise ValueError("Dosyada ses parçası yok.")
    raw = media.load_audio(path, track, progress, cancelled)
    if not len(raw):
        raise ValueError("Ses okunamadı.")
    with av.open(path) as box:
        stream = box.streams[track.index]
        offset = round(
            ((stream.start_time or 0) * float(stream.time_base) - (box.start_time or 0) / av.time_base) * media.RATE
        )
    if 0 < offset < 30 * media.RATE:
        raw = np.pad(raw, (offset, 0))
    elif offset < 0:
        raw = raw[-offset:]
    return raw, waveform(raw)


def nearby_cuts(path, start, end, cancelled):
    """Yalnızca iki kenarın yakınında kare farkını ölç. Uzun repliklerde de işlem sınırlı kalır."""
    cuts = []
    with av.open(path) as box:
        if not box.streams.video:
            return []
        video = box.streams.video[0]
        origin = (box.start_time or 0) / av.time_base
        for point in (start, end):
            box.seek(max(0, round((origin + point / 1000 - 0.3) * av.time_base)))
            prev = None
            for frame in box.decode(video):
                if cancelled():
                    raise Cancelled()
                if frame.time is None:
                    continue
                ms = round((frame.time - origin) * 1000)
                if ms < point - 300:
                    continue
                if ms > point + 250:
                    break
                gray = frame.reformat(width=48, height=27, format="gray").to_ndarray().astype(float)
                if prev is not None and np.abs(gray - prev).mean() > 42:
                    cuts.append(ms)
                prev = gray
    return sorted(set(cuts))


def align(cue, lower, upper, regions, cuts):
    """Konuşmaya en yakın sınırlar. Kesmeye yalnızca konuşmayı kırpmadan yaklaş."""

    def near(x, values, dist):
        return min((a for a in values if abs(x - a) <= dist), key=lambda a: abs(x - a), default=x)

    start = near(cue.start, (a for a, b in regions if b > cue.start), 320)
    end = near(cue.end, (b for a, b in regions if a < cue.end), 320)
    start = max(lower, near(start, (x for x in cuts if x <= start), 110), cue.start - 350)
    end = min(upper, near(end, (x for x in cuts if x >= end), 110), cue.end + 350)
    if end - start < 250 or abs(start - cue.start) > 350 or abs(end - cue.end) > 350:
        return cue.start, cue.end
    return start, end


def timing(path, audio, cues, row, cancelled):
    c = cues[row]
    low = max(0, c.start - 2800)
    high = min(c.end + 2800, low + 60000)
    if c.end > high:
        raise ValueError("Önce uzun satırı böl.")
    samples = audio[low * 16 : high * 16]
    activity = voices.listen(samples, cancelled=cancelled)
    regions = [(low + round(a * 1000), low + round(b * 1000)) for a, b in activity.regions()]
    cuts = nearby_cuts(path, c.start, c.end, cancelled)
    return align(
        c,
        cues[row - 1].end if row else 0,
        cues[row + 1].start if row + 1 < len(cues) else len(audio) // 16,
        regions,
        cuts,
    )


def match_voice(audio, cues: list[Cue], row, cancelled):
    """Yalnızca bu projede kullanıcının etiketlediği tek konuşmacılı satırları karşılaştır."""

    def vector(c):
        clip = audio[max(0, c.start) * 16 : min(c.end, c.start + 8000) * 16]
        if c.song or len(dialog(c.source)) != 1 or len(clip) < 8000 or np.std(clip) < 0.004:
            return None
        return voices.voice(clip)

    target = vector(cues[row])
    if target is None:
        raise ValueError("En az yarım saniyelik, tek kişilik ve sesli bir replik seç.")
    scores = {}
    count = {}
    for j in sorted(range(len(cues)), key=lambda j: abs(row - j)):
        if cancelled():
            raise Cancelled()
        c = cues[j]
        if j == row or not c.speaker or count.get(c.speaker, 0) >= 3:
            continue
        v = vector(c)
        if v is not None:
            count[c.speaker] = count.get(c.speaker, 0) + 1
            scores[c.speaker] = max(scores.get(c.speaker, -1), float(v @ target))
    if not scores:
        raise ValueError("Önce başka bir satıra konuşmacı adı kaydet.")
    return sorted(scores.items(), key=lambda pair: -pair[1])[:3]


@dataclass
class Usage:
    requests: int = 0
    tokens: int = 0
    prompt: int = 0
    reply: int = 0
    unknown: int = 0
    dollars: float = 0.0

    def add(self, llm, settings):
        self.requests += llm.requests
        self.tokens += llm.tokens
        self.prompt += llm.input_tokens
        self.reply += llm.output_tokens
        if settings.input_rate or settings.output_rate:
            self.dollars += (llm.input_tokens * settings.input_rate + llm.output_tokens * settings.output_rate) / 1e6
            self.unknown += llm.unpriced
        else:
            self.unknown += llm.requests
