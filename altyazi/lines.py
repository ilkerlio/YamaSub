"""Tanınan kelimelerden altyazı satırı kurar: cümle sonuna, nefese ve konuşan kişiye göre böler.

İki kişinin sözü hiçbir zaman aynı cümle gibi birleştirilmez. Araları kısaysa aynı altyazıda "-" ile alt alta,
uzunsa ayrı altyazıda yazılır.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np

from . import voices
from .subs import Cue
from .voices import DIFFERENT, RATE, SAME, UNSURE, Activity

SENTENCE_END = "。！？!?…."
MAX_MS = 6000
MAX_CHARS = {"ja": 32, "zh": 32, "ko": 40}
MIN_MS = 800
GAP_MS = 700  # bundan uzun sessizlikte satır her zaman biter
PAUSE_MS = 250  # cümle içindeki nefes sayılacak en kısa sessizlik
DIALOG_GAP_MS = 600  # iki kişinin arası bundan kısaysa aynı altyazıda "-" ile yazılır
DIALOG_SHARE = 0.56  # "-" ile yazılan her parça, bir satıra sığacak en fazla harfin bu kadarı olabilir
LEAD_MS = 50  # yazı konuşmadan bu kadar önce belirir


@dataclass
class Word:
    start: int  # milisaniye
    end: int
    text: str
    segment: int = 0
    sure: float = 1.0


@dataclass
class Speech:
    """Tek nefeste söylenen parça."""
    words: list[Word]
    start: int
    end: int
    turn: bool = False  # öncesinde kişi değişimi görüldü
    clear: bool = True  # öncesinde cümle sonu veya sessizlik var. Yoksa sınırı yalnızca kişi değişimi koydu

    @property
    def text(self) -> str:
        return "".join(w.text for w in self.words).strip()


def _ends(text: str) -> bool:
    return text.strip()[-1:] in SENTENCE_END and bool(text.strip())


def _clumsy(word: Word) -> int:
    """Bu kelimeyle satır başlatmanın kötülüğü: küçük kanayla satır başlamaz, hiragana genelde ektir."""
    first = word.text.strip()[:1]
    return 1000 if first and first in "っゃゅょぁぃぅぇぉんー、。？！" else 150 if "ぁ" <= first <= "ん" else 0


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
        end, start = w.text.strip()[-1:], after.text.strip()[:1]
        particle = 120 if end and end in "はがをにでともへの" else 0
        # 呼|びかけ: kanjinin arkasındaki hiragana çoğunlukla aynı sözcüğün devamıdır
        inside = 400 if "一" <= end <= "鿿" and "ぁ" <= start <= "ん" and start not in "はがをにでともへのや" else 0
        score = pause + comma + particle - inside - _clumsy(after) + 250 * length / total
        if score > best_score:
            best, best_score = i, score
    return best


def _fit(words: list[Word], max_chars: int, max_ms: int = MAX_MS) -> list[list[Word]]:
    """Bir satıra veya süre sınırına sığmayan konuşmayı uygun yerlerden böler."""
    out: list[list[Word]] = []
    buf: list[Word] = []
    for w in words:
        while buf and (sum(len(x.text) for x in buf) + len(w.text) > max_chars or w.end - buf[0].start > max_ms):
            count = _best_cut(buf, w)
            out.append(buf[:count])
            buf = buf[count:]
        buf.append(w)
    # Bölme sonunda tek başına kalan küçük parça öncekine geri eklenir
    size = [sum(len(w.text) for w in part) for part in (out[-1] if out else [], buf)]
    if out and size[1] <= max_chars // 4 and sum(size) <= max_chars * 1.35 \
            and buf[-1].end - out[-1][0].start <= max_ms + 1000:
        out[-1] = out[-1] + buf
    else:
        out.append(buf)
    return [part for part in out if "".join(w.text for w in part).strip()]


def _pauses(activity: Activity) -> list[tuple[int, int]]:
    """Konuşma aralıklarının arasındaki sessizlikler, milisaniye."""
    found = activity.regions(join=PAUSE_MS / 1000, least=0.1)
    return [(int(a[1] * 1000), int(b[0] * 1000)) for a, b in zip(found, found[1:])]


class _Between:
    """Verilen kelime aralarını zamana göre arar. i sırası, i. kelimeden önceki ara demektir."""

    def __init__(self, words: list[Word], among: Iterable[int]):
        self.words = words
        self.places = sorted(((words[i - 1].end + words[i].start) / 2, i) for i in among)

    def nearest(self, start: int, end: int, reach: int) -> int | None:
        """start-end anına en yakın, satır başlatmaya en uygun ara."""
        best, best_cost = None, float(reach)
        first = bisect_left(self.places, (start - reach - 150, 0))
        for at, i in self.places[first:]:
            if at > end + reach + 150:
                break
            cost = max(0, start - at, at - end) + _clumsy(self.words[i]) - (150 if _ends(self.words[i - 1].text) else 0)
            if cost < best_cost:
                best, best_cost = i, cost
        return best


def split_speech(words: list[Word], activity: Activity | None = None) -> list[Speech]:
    """Kelimeleri cümle sonlarından, sessizliklerden ve kişi değişimlerinden böler."""
    if not words:
        return []
    cuts: dict[int, tuple[int, int]] = {}  # kelime sırası -> önceki parçanın sonu, sonrakinin başı
    turns: set[int] = set()
    inner = range(1, len(words))
    anywhere = _Between(words, inner)
    if activity:
        for a, b in _pauses(activity):
            if (i := anywhere.nearest(a, b, 400)) is not None:
                cuts[i] = (a, b)
    borders = {i for i in inner if i in cuts or words[i].start - words[i - 1].end > GAP_MS or _ends(words[i - 1].text)
               or words[i - 1].segment != words[i].segment}
    if activity:
        likely = _Between(words, borders)
        for t in (int(t * 1000) for t in activity.changes):
            # Değişim çoğu kez zaten bir cümle sonuna denk gelir. Gelmiyorsa en yakın kelime arası alınır
            i = likely.nearest(t, t, 500) or anywhere.nearest(t, t, 300)
            if i is not None:
                turns.add(i)
    out, first = [], 0
    for i in (*sorted(borders | turns), len(words)):
        part = words[first:i]
        start = max(part[0].start, cuts[first][1]) if first in cuts else part[0].start
        end = min(part[-1].end, cuts[i][0]) if i in cuts else part[-1].end
        if activity:
            start, end = _settle(activity, start, end)
        if "".join(w.text for w in part).strip():
            out.append(Speech(part, start, max(end, start + 100), first in turns, first in borders))
        first = i
    return out


def _settle(activity: Activity, start: int, end: int) -> tuple[int, int]:
    """Whisper'ın öne çektiği başı ve sarkıttığı sonu gerçek konuşmanın olduğu yere oturtur."""
    step = voices.STEP * 1000
    first = int(start / step)
    loud = np.flatnonzero(activity.speech[first:int(end / step) + 1] > 0.5)
    if not len(loud):
        return start, end
    return max(start, int((first + loud[0]) * step) - LEAD_MS), min(end, int((first + loud[-1]) * step) + 100)


def _joined(a: Speech, b: Speech, link: str) -> bool:
    """Art arda iki parça aynı cümlenin devamı mı?

    Biten cümleye hiçbir zaman ekleme yapılmaz. Aynı kişinin kısa cümlelerini birleştirmek denendi: ses modeli çok kısa
    sözde yanıldığı için birleştirmelerin üçte biri iki ayrı kişiyi karıştırıyordu.
    """
    if b.start - a.end > GAP_MS or _ends(a.text):
        return False
    if link == DIFFERENT:  # yarım kalan sözden sonra küçücük bir parça başka kişi sayılmaz, ölçüm orada güvenilmez
        return not b.clear and min(a.end - a.start, b.end - b.start) < 400
    return link == SAME or not (b.turn and b.clear)


def build(words: list[Word], max_chars: int, activity: Activity | None = None, audio: np.ndarray | None = None,
          cancelled: Callable[[], bool] = lambda: False) -> list[Cue]:
    """Kelimelerden altyazı satırları. activity ve audio yoksa yalnızca metne ve kelime zamanlarına bakılır."""
    parts = split_speech(words, activity)
    if audio is not None:
        clips = [audio[p.start * RATE // 1000:p.end * RATE // 1000][:4 * RATE] for p in parts]
        links = voices.relations(clips, [p.turn for p in parts[1:]], cancelled)
    else:
        links = [UNSURE] * (len(parts) - 1)

    groups: list[list[Speech]] = []
    borders: list[str] = []  # gruplar arasındaki ilişki
    for i, part in enumerate(parts):
        if groups and _joined(groups[-1][-1], part, links[i - 1]):
            groups[-1].append(part)
        else:
            if groups:
                borders.append(links[i - 1])
            groups.append([part])

    cues: list[Cue] = []
    links = []  # bundan sonra: art arda iki satır farklı kişilere mi ait?
    for i, group in enumerate(groups):
        pieces = _fit([w for p in group for w in p.words], max_chars)
        for n, piece in enumerate(pieces):
            start = group[0].start if n == 0 else piece[0].start
            end = group[-1].end if n == len(pieces) - 1 else piece[-1].end
            if cues:
                links.append(borders[i - 1] if n == 0 else SAME)
            cues.append(Cue(start, max(end, start + 100), "".join(w.text for w in piece).strip()))
    cues = _dialogs(cues, links, max_chars)

    # Çok kısa satırları uzat, ama sonraki satırla çakıştırma
    for i, cue in enumerate(cues):
        limit = cues[i + 1].start if i + 1 < len(cues) else cue.start + MIN_MS
        cue.end = max(cue.end, min(cue.start + MIN_MS, limit))
        if i + 1 < len(cues):
            cue.end = min(cue.end, max(cue.start + 100, cues[i + 1].start))
    return cues


def _dialogs(cues: list[Cue], links: list[str], max_chars: int) -> list[Cue]:
    """Farklı kişilerin arası kısa olan sözlerini aynı altyazıda "-" ile alt alta yazar."""
    limit = max_chars * DIALOG_SHARE

    def pair(i: int) -> bool:
        if i + 1 >= len(cues):
            return False
        a, b = cues[i], cues[i + 1]
        # Soru ve hemen ardından gelen cevap: ses belirsizse bile iki kişidir
        reply = links[i] == UNSURE and a.source[-1:] in "?？" and b.source[-1:] not in "?？"
        return ((links[i] == DIFFERENT or reply) and b.start - a.end <= DIALOG_GAP_MS and b.end - a.start <= MAX_MS
                and max(len(a.source), len(b.source)) <= limit)

    out, i = [], 0
    while i < len(cues):
        # Üç kişi art arda konuşuyorsa birbirine en yakın olan ikisi eşlenir
        if pair(i) and not (pair(i + 1) and cues[i + 2].start - cues[i + 1].end < cues[i + 1].start - cues[i].end
                            and cues[i].end - cues[i].start >= MIN_MS):
            a, b = cues[i], cues[i + 1]
            out.append(Cue(a.start, b.end, f"-{a.source}\n-{b.source}"))
            i += 2
        else:
            out.append(cues[i])
            i += 1
    return out


# --- şarkı sözleri ---

LYRIC_CHARS = 26  # Latin harfiyle yazılınca tek satıra sığan en uzun Japonca söz
LYRIC_MS = 10000
_JAPANESE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff々]")


def lyrics(words: list[Word]) -> list[tuple[int, int, str]]:
    """Şarkıda dize sınırı: Whisper'ın parça değişimi, dizeler arasına koyduğu boşluk veya uzun ara."""
    verses: list[list[Word]] = []
    for w in words:
        before = verses[-1][-1] if verses else None
        spaced = before is not None and w.text[:1] in " \u3000" and bool(_JAPANESE.search(w.text)) \
            and bool(_JAPANESE.search(before.text))
        if before is None or w.segment != before.segment or spaced or w.start - before.end > GAP_MS:
            verses.append([w])
        else:
            verses[-1].append(w)
    parts: list[list[Word]] = []
    for verse in verses:
        # Tek başına okunamayacak kadar kısa dize öncekine eklenir
        if parts and parts[-1][-1].segment == verse[0].segment and verse[0].start - parts[-1][-1].end <= GAP_MS \
                and min(parts[-1][-1].end - parts[-1][0].start, verse[-1].end - verse[0].start) < 1200 \
                and sum(len(w.text) for w in parts[-1] + verse) <= LYRIC_CHARS:
            parts[-1] += verse
        else:
            parts.append(verse)
    out = []
    for part in parts:
        latin = not any(_JAPANESE.search(w.text) for w in part)
        for piece in _fit(part, LYRIC_CHARS * (2 if latin else 1), LYRIC_MS):
            text = re.sub(r"\s+", " ", "".join(w.text for w in piece)).strip(" 、。,")
            if text:
                out.append([piece[0].start, piece[-1].end, text])
    for a, b in zip(out, out[1:]):  # arada boşluk yanıp sönmesin, satırlar üst üste binmesin
        a[1] = b[0] if b[0] - a[1] < 600 else max(a[1], min(a[0] + 1000, b[0]))
    return [tuple(x) for x in out if x[1] > x[0]]
