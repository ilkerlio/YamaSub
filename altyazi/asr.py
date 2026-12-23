"""Ses tanıma: videodaki konuşmayı zaman damgalı satırlara çevirir (faster-whisper).

Whisper tek başına üç hata yapıyordu, her birinin çözümü burada:
- Yüksek müziğin altındaki konuşmayı atlıyordu. Müzik önce kısılır (vocals), konuşma yerlerini ayrı bir model
  bulur (voices), yine de yazısı çıkmayan yerler ikinci kez dinlenir.
- Noktalama yazmadığı için farklı kişilerin cümleleri birleşiyordu. Her pencereye noktalı bir örnek cümle verilir.
- Kelimelerin başını öne çekiyordu. Satırlar gerçek konuşmanın başına oturtulur (lines).

Opening ve ending konuşmadan ayrı dinlenir (songs).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from . import lines, media, models, songs, vocals, voices
from .lines import MAX_CHARS, Word
from .subs import Cancelled, Cue, Document
from .voices import RATE, Activity

Progress = Callable[[int, str], None]
Cancel = Callable[[], bool]

QUIET = 0.25  # konuşma tanınırken müzik bu orana kısılır. Tamamen silmek sesi de bozuyor
STYLE = {"ja": "今日はいい天気ですね。"}  # noktalama örneği. "！" kullanma: model onu bazen "１" yazıyor
MISSED = 0.8  # saniye; yazısı olmayan konuşma bundan uzunsa ikinci kez dinlenir
# Whisper sessizlikte ve müzikte eğitim verisindeki video kapanışlarını uydurabiliyor
_INVENTED = re.compile(r"(ご視聴|ご覧いただき).*ありがとう|チャンネル登録|高評価|字幕(作成|制作|by)|次回予告|"
                       r"thank(s| you) for watching|subtitles? by|amara\.org|altyazı m\.?k", re.I)
_EXAMPLES = {re.sub(r"\W", "", text) for text in STYLE.values()}


@dataclass
class Segment:
    words: list[Word]
    sure: float  # modelin ortalama log olasılığı

    @property
    def text(self) -> str:
        return "".join(w.text for w in self.words).strip()


def _made_up(text: str) -> bool:
    """Metin konuşma yokken uydurulan kalıplardan mı?"""
    bare = re.sub(r"\W", "", text)
    return not bare or bare in _EXAMPLES or bool(_INVENTED.search(text))


def clean_cues(cues: list[Cue]) -> list[Cue]:
    """Whisper'ın bilinen hatalarını ayıklar: uydurma kapanışlar ve takılıp tekrar eden metin."""
    out: list[Cue] = []
    run = 0
    for cue in cues:
        cue.source = re.sub(r"(.{1,12}?)\1{7,}", lambda m: m.group(1) * 3 + "…", cue.source)
        if _made_up(cue.source):
            continue
        run = run + 1 if out and out[-1].source == cue.source else 1
        if run > 3:  # aynı satır art arda dördüncü kez geliyorsa döngüye girmiştir
            continue
        out.append(cue)
    return out


def transcribe_options(language: str, hotwords: str) -> dict:
    hint = " ".join(x for x in (hotwords, STYLE.get(language, "")) if x)
    return {
        "language": language or None,
        "beam_size": 5,
        "vad_filter": False,  # konuşma yerlerini voices buluyor
        "word_timestamps": True,
        "condition_on_previous_text": False,  # aynı satırı tekrar etme döngüsünü önler
        "hotwords": hint or None,
    }


def _clips(activity: Activity, length: float, skip: list[tuple[float, float]] = ()) -> list[tuple[float, float]]:
    """Dinlenecek aralıklar: konuşmalar, uçlarında biraz pay ve aralarındaki kısa sessizliklerle."""
    out: list[list[float]] = []
    for a, b in activity.regions():
        a, b = max(0.0, a - 0.4), min(length, b + 0.4)
        for s, e in skip:  # şarkı ayrı dinlenir
            if a < e and b > s:
                a, b = (e, b) if b - e > s - a else (a, s)
        if b - a < 0.2:
            continue
        if out and a - out[-1][1] < 1.2 and not any(out[-1][1] <= s < a for s, _ in skip):
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


class Listener:
    """Belleğe alınmış Whisper modeli."""

    def __init__(self, model_name: str, progress: Progress, cancelled: Cancel):
        import ctranslate2

        self.name, self.cancelled = model_name, cancelled
        progress(0, "Ses modeli belleğe alınıyor…")
        self.device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        try:
            self._load()
        except RuntimeError:  # CUDA kütüphaneleri eksik
            if self.device == "cpu":
                raise
            self._leave_cuda(progress)

    def _load(self):
        from faster_whisper import WhisperModel

        self.model = WhisperModel(self.name, device=self.device,
                                  compute_type="int8_float16" if self.device == "cuda" else "int8")

    def _leave_cuda(self, progress: Progress):
        progress(0, "Ekran kartı kullanılamadı, işlemciyle devam ediliyor…")
        self.device = "cpu"
        self._load()

    def hear(self, audio: np.ndarray, clips: list[tuple[float, float]], options: dict, progress: Progress,
             note: str = "Ses tanınıyor") -> tuple[list[Segment], str]:
        """Aralıkları arka arkaya koyup tek seferde dinler, zamanları asıl yerlerine çevirir."""
        if not clips:
            return [], options.get("language") or ""
        parts = [audio[int(a * RATE):int(b * RATE)] for a, b in clips]
        starts = np.cumsum([0] + [len(p) for p in parts]) / RATE

        def back(t: float, middle: float) -> int:
            """Birleşik sesteki anın asıl zamanı, milisaniye."""
            k = min(len(clips) - 1, max(0, int(np.searchsorted(starts, middle, side="right")) - 1))
            a, b = clips[k]
            return int(1000 * min(b, max(a, a + t - starts[k])))

        try:
            return self._listen(np.concatenate(parts), options, back, progress, note)
        except RuntimeError:  # belleği yetmedi veya sürücü sorunu
            if self.device == "cpu":
                raise
            self._leave_cuda(progress)
            return self._listen(np.concatenate(parts), options, back, progress, note)

    def _listen(self, audio, options, back, progress, note):
        if self.cancelled():
            raise Cancelled()
        found, info = self.model.transcribe(audio, **options)
        out: list[Segment] = []
        for seg in found:
            if self.cancelled():
                raise Cancelled()
            words = [Word(back(w.start, (w.start + w.end) / 2), back(w.end, (w.start + w.end) / 2), w.word, len(out),
                          w.probability) for w in seg.words or []]
            if words:
                out.append(Segment(words, seg.avg_logprob))
            done = int(100 * seg.end / info.duration) if info.duration else 0
            progress(min(done, 99), f"{note}: {seg.text.strip()[:40]}")
        return out, info.language


def _flat(segment: Segment) -> bool:
    """Whisper bazı pencerelerde örneğe uymayıp yarım dakikayı noktasız tek cümle olarak yazıyor."""
    return len(segment.text) > 26 and not any(c in lines.SENTENCE_END for c in segment.text[:-1])


def _again(listener: Listener, audio: np.ndarray, activity: Activity, segment: Segment, options: dict,
           progress: Progress) -> list[Segment]:
    """Noktasız çıkan uzun parçayı, en uzun sessizliklerinden 15 saniyeden kısa parçalara bölüp yeniden dinler."""
    a, b = segment.words[0].start / 1000, segment.words[-1].end / 1000
    pieces = [(a - 0.2, b + 0.2)]
    quiet = [(y, z) for (_, y), (z, _) in zip(activity.regions(), activity.regions()[1:]) if a < y and z < b]
    while pieces[-1][1] - pieces[-1][0] > 15:
        s, e = pieces.pop()
        inside = [(z - y, (y + z) / 2) for y, z in quiet if s + 4 < y < s + 15 and z < e - 2]
        cut = max(inside)[1] if inside else s + 14
        pieces += [(s, cut), (cut, e)]
    out: list[Segment] = []
    for piece in pieces:
        found, _ = listener.hear(audio, [(max(0.0, piece[0]), min(len(audio) / RATE, piece[1]))], options, progress)
        out += found
    size = sum(len(s.text) for s in out)
    return out if size > 0.6 * len(segment.text) and sum(len(s.text) for s in out if _flat(s)) < size / 2 else [segment]


def _uncovered(activity: Activity, spans: list[tuple[int, int]], least: float) -> list[tuple[float, float]]:
    """Konuşma duyulan ama yazısı olmayan yerler, saniye."""
    step = voices.STEP
    free = activity.speech > 0.5
    for a, b in spans:
        free[max(0, int((a / 1000 - 0.15) / step)):int((b / 1000 + 0.15) / step) + 1] = False
    return Activity(free.astype(np.float32), []).regions(least=least, join=0.5)


def _second_look(listener: Listener, voice: np.ndarray, activity: Activity, words: list[Word], options: dict,
                 progress: Progress, skip: list[tuple[float, float]]) -> list[Word]:
    """Yazısı çıkmamış konuşmaları, müziği tamamen silinmiş sesle yeniden dinler.

    Bu turda uydurma riski yüksektir, bu yüzden yalnızca modelin emin olduğu ve kendini tekrar etmeyen metin alınır.
    """
    spans = [(p.start, p.end) for p in lines.split_speech(words, activity)]
    spans += [(int(a * 1000), int(b * 1000)) for a, b in skip]
    length = len(voice) / RATE
    missed = [(max(0.0, a - 0.3), min(length, b + 0.3)) for a, b in _uncovered(activity, spans, MISSED)]
    if not missed:
        return []
    found, _ = listener.hear(voice, missed, options, progress, "Atlanan konuşmalar dinleniyor")
    texts = [re.sub(r"\W", "", s.text) for s in found]
    out: list[Word] = []
    for segment, text in zip(found, texts):
        sure = sum(w.sure for w in segment.words) / len(segment.words)
        if segment.sure < -0.9 or sure < 0.5 or _made_up(segment.text) or texts.count(text) > 2:
            continue
        a, b = segment.words[0].start, segment.words[-1].end
        if any(min(b, e) - max(a, s) > 0.5 * (b - a) for s, e in spans):
            continue
        out += [Word(w.start, w.end, w.text, 100000 + w.segment, w.sure) for w in segment.words]
    return out


def _sing(listener: Listener, audio: np.ndarray, section: songs.Section, language: str, progress: Progress) -> None:
    """Şarkının sözlerini dinler. Örnek cümle verilmez, yoksa dizeler konuşma gibi noktalanıp birleşiyor."""
    options = {**transcribe_options(language, ""), "hotwords": None}
    found, _ = listener.hear(audio, [(max(0.0, section.start), min(len(audio) / RATE, section.end))], options, progress,
                             f"{songs.NAMES[section.kind]} dinleniyor")
    texts = [s.text for s in found]
    words = [w for s in found if s.sure > -1.2 and not _made_up(s.text) and texts.count(s.text) < 6 for w in s.words]
    section.cues = songs.make_cues(lines.lyrics(words), section.kind)


def _decode(path: str, language: str, progress: Progress, cancelled: Cancel) -> np.ndarray:
    track = media.pick_audio(media.probe(path), language)
    if not track:
        raise ValueError("Bu dosyada ses bulunamadı.")
    return media.load_audio(path, track, progress, cancelled)


def transcribe(path: str, model_name: str, language: str, hotwords: str, progress: Progress,
               cancelled: Cancel = lambda: False,
               find_songs: Callable[[np.ndarray], list[songs.Section]] = lambda audio: []) -> Document:
    """Videodaki bütün konuşma ve bulunan şarkılar. find_songs sesi alır, şarkıların yerini döner."""
    model_name = models.ensure_model(model_name, progress, cancelled)
    audio = _decode(path, language, lambda p, m: progress(p // 20, m), cancelled)
    if not len(audio):
        return Document()
    length = len(audio) / RATE

    progress(5, "Opening ve ending aranıyor…")
    sections = find_songs(audio)
    skip = [(s.start, s.end) for s in sections]
    voice = vocals.isolate(audio, lambda p: progress(5 + p * 7 // 100, "Müzik konuşmadan ayrılıyor…"), cancelled)
    clear = voice + QUIET * (audio - voice)
    activity = voices.listen(clear, lambda p: progress(12 + p * 3 // 100, "Konuşma yerleri bulunuyor…"), cancelled)
    listener = Listener(model_name, lambda p, m: progress(15, m), cancelled)
    options = transcribe_options(language, hotwords)
    progress(15, "Konuşma çözümleniyor, ilk satırlar 1-2 dakika sürebilir…")
    found, lang = listener.hear(clear, _clips(activity, length, skip), options,
                                lambda p, m: progress(15 + p * 65 // 100, m))
    if lang in STYLE:
        found = [part for s in found for part in
                 (_again(listener, clear, activity, s, options, lambda p, m: progress(80, m)) if _flat(s) else [s])]
    words: list[Word] = []
    for n, s in enumerate(s for s in found if s.sure > -1.0 and not _made_up(s.text)):
        words += [Word(w.start, w.end, w.text, n, w.sure) for w in s.words]
    words += _second_look(listener, voice, activity, words, options, lambda p, m: progress(80 + p * 8 // 100, m), skip)
    words.sort(key=lambda w: w.start)
    for s in sections:
        if not s.cues:
            _sing(listener, clear, s, language, lambda p, m: progress(88 + p * 5 // 100, m))
    progress(93, "Konuşan kişiler ayırt ediliyor…")
    cues = clean_cues(lines.build(words, MAX_CHARS.get(lang, 80), activity, clear, cancelled))
    known = [(c.start, c.end) for c in cues] + [(int(a * 1000), int(b * 1000)) for a, b in skip]
    gaps = _uncovered(activity, known, MISSED)
    cues = sorted(cues + [c for s in sections for c in s.cues], key=lambda c: c.start)
    return Document(cues, gaps=[(int(a * 1000), int(b * 1000)) for a, b in gaps])


def transcribe_song(path: str, model_name: str, language: str, start: float, end: float, kind: str,
                    progress: Progress, cancelled: Cancel = lambda: False) -> list[Cue]:
    """Kullanıcının gösterdiği aralığı şarkı olarak yeniden dinler. Süreler saniye."""
    model_name = models.ensure_model(model_name, progress, cancelled)
    audio = _decode(path, language, lambda p, m: progress(p // 3, m), cancelled)
    first = max(0, int((start - 2) * RATE))
    part = audio[first:int((end + 2) * RATE)]
    if not len(part):
        raise ValueError("Bu aralıkta ses yok.")
    voice = vocals.isolate(part, lambda p: progress(33 + p * 12 // 100, "Müzik kısılıyor…"), cancelled)
    listener = Listener(model_name, lambda p, m: progress(45, m), cancelled)
    section = songs.Section(start - first / RATE, end - first / RATE, kind)
    _sing(listener, voice + QUIET * (part - voice), section, language, lambda p, m: progress(50 + p // 2, m))
    shift = first * 1000 // RATE
    for c in section.cues:
        c.start, c.end = c.start + shift, c.end + shift
    return section.cues
