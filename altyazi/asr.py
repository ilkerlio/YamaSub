"""Ses tanıma: videodaki konuşmayı zaman damgalı satırlara çevirir (faster-whisper)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable

from . import media, models
from .subs import Cancelled, Cue

SENTENCE_END = "。！？!?…."
MAX_MS = 6000
MAX_CHARS = {"ja": 32, "zh": 32, "ko": 40}
MIN_MS = 800
GAP_MS = 700
# Whisper sessizlikte ve müzikte eğitim verisindeki video kapanışlarını uydurabiliyor
_INVENTED = re.compile(r"(ご視聴|ご覧いただき).*ありがとう|チャンネル登録|高評価|字幕(作成|制作|by)|"
                       r"thank(s| you) for watching|subtitles? by|amara\.org|altyazı m\.?k", re.I)


@dataclass
class Word:
    start: int
    end: int
    text: str


def _best_cut(buf: list[Word], following: Word) -> int:
    """Uzun metin için en doğal bölme yeri: virgül veya en uzun nefes arası, sona yakın olan tercih edilir."""
    total = sum(len(w.text) for w in buf)
    best, best_score, length = len(buf), float("-inf"), 0
    for i, w in enumerate(buf, 1):
        length += len(w.text)
        if length < total * 0.35:
            continue
        after = buf[i] if i < len(buf) else following
        pause = min(after.start - w.end, 500)
        comma = 400 if w.text.strip()[-1:] in "、,;，" else 0
        particle = 120 if w.text.strip()[-1:] in "はがをにでともへの" and w.text.strip() else 0
        nxt = after.text.strip()[:1]
        # Kelime ortasından bölme: küçük kana ile satır başlamaz, hiragana genelde önceki kelimenin ekidir
        broken = 1000 if nxt and nxt in "っゃゅょぁぃぅぇぉんー、。" else 150 if "ぁ" <= nxt <= "ん" else 0
        score = pause + comma + particle - broken + 250 * length / total
        if score > best_score:
            best, best_score = i, score
    return best


def words_to_cues(words: Iterable[Word], max_chars: int) -> list[Cue]:
    """Kelimeleri cümle sonu, sessizlik, süre ve uzunluğa göre satırlara böler."""
    cues: list[Cue] = []
    buf: list[Word] = []

    def flush(count: int) -> None:
        part = buf[:count]
        del buf[:count]
        text = "".join(w.text for w in part).strip()
        if text:
            cues.append(Cue(part[0].start, part[-1].end, text))

    for w in words:
        if buf and w.start - buf[-1].end > GAP_MS:
            flush(len(buf))
        while buf and (sum(len(x.text) for x in buf) + len(w.text) > max_chars or w.end - buf[0].start > MAX_MS):
            flush(_best_cut(buf, w))
        buf.append(w)
        if w.text.strip()[-1:] and w.text.strip()[-1] in SENTENCE_END:
            flush(len(buf))
    flush(len(buf))

    # Bölme sonrası tek başına kalan küçük parçayı önceki satıra geri ekle
    i = 1
    while i < len(cues):
        a, b = cues[i - 1], cues[i]
        if (len(b.source) <= max_chars // 4 and b.start - a.end < 100 and a.source[-1] not in SENTENCE_END
                and len(a.source) + len(b.source) <= max_chars * 1.35 and b.end - a.start <= MAX_MS + 1000):
            space = " " if max_chars > 40 else ""
            cues[i - 1:i + 1] = [Cue(a.start, b.end, a.source + space + b.source)]
        else:
            i += 1

    # Çok kısa satırları uzat, ama sonraki satırla çakıştırma
    for i, cue in enumerate(cues):
        wanted = max(cue.end, cue.start + MIN_MS)
        limit = cues[i + 1].start if i + 1 < len(cues) else wanted
        cue.end = max(cue.end, min(wanted, limit))
    return cues


def clean_cues(cues: list[Cue]) -> list[Cue]:
    """Whisper'ın bilinen hatalarını ayıklar: uydurma kapanışlar ve takılıp tekrar eden metin."""
    out: list[Cue] = []
    run = 0
    for cue in cues:
        cue.source = re.sub(r"(.{1,12}?)\1{7,}", lambda m: m.group(1) * 3 + "…", cue.source)
        if _INVENTED.search(cue.source) or not re.search(r"\w", cue.source):
            continue
        run = run + 1 if out and out[-1].source == cue.source else 1
        if run > 3:  # aynı satır art arda dördüncü kez geliyorsa döngüye girmiştir
            continue
        out.append(cue)
    return out


def transcribe_options(language: str, hotwords: str) -> dict:
    return {
        "language": language or None,
        "beam_size": 5,
        "vad_filter": True,  # müzik ve sessizlikte uydurma metni azaltır
        "word_timestamps": True,
        "condition_on_previous_text": False,  # aynı satırı tekrar etme döngüsünü önler
        "hotwords": hotwords or None,
    }


def _run(audio, model_name: str, device: str, options: dict,
         progress: Callable[[int, str], None], cancelled: Callable[[], bool]) -> tuple[list[Word], str]:
    from faster_whisper import WhisperModel

    progress(0, "Ses modeli belleğe alınıyor…")
    model = WhisperModel(model_name, device=device,
                         compute_type="int8_float16" if device == "cuda" else "int8")
    if cancelled():
        raise Cancelled()
    progress(1, "Konuşma çözümleniyor, ilk satırlar 1-2 dakika sürebilir…")
    segments, info = model.transcribe(audio, **options)
    words: list[Word] = []
    for seg in segments:
        if cancelled():
            raise Cancelled()
        if seg.words:
            words += [Word(int(w.start * 1000), int(w.end * 1000), w.word) for w in seg.words]
        else:
            words.append(Word(int(seg.start * 1000), int(seg.end * 1000), seg.text))
        done = int(100 * seg.end / info.duration) if info.duration else 0
        progress(min(done, 99), f"Ses tanınıyor: {seg.text.strip()[:40]}")
    return words, info.language


def transcribe(path: str, model_name: str, language: str, hotwords: str,
               progress: Callable[[int, str], None],
               cancelled: Callable[[], bool] = lambda: False) -> list[Cue]:
    import ctranslate2

    track = media.pick_audio(media.probe(path), language)
    if not track:
        raise ValueError("Bu dosyada ses bulunamadı.")
    model_name = models.ensure_model(model_name, progress, cancelled)
    audio = media.load_audio(path, track, lambda p, m: progress(p // 20, m), cancelled)
    if not len(audio):
        return []

    def report(p: int, m: str) -> None:
        progress(5 + p * 95 // 100, m)

    options = transcribe_options(language, hotwords)
    if ctranslate2.get_cuda_device_count() > 0:
        try:
            words, lang = _run(audio, model_name, "cuda", options, report, cancelled)
        except RuntimeError:  # CUDA kütüphaneleri eksik ya da bellek yetmedi
            report(0, "Ekran kartı kullanılamadı, işlemciyle devam ediliyor…")
            words, lang = _run(audio, model_name, "cpu", options, report, cancelled)
    else:
        words, lang = _run(audio, model_name, "cpu", options, report, cancelled)
    return clean_cues(words_to_cues(words, MAX_CHARS.get(lang, 80)))
