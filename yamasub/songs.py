"""Opening ve ending: nerede başlıyor, sözleri ne, aynısı önceki bölümlerde var mı?

Yeri sırayla şuralardan bulunur: önceki bölümlerle aynı olan ses, videonun bölüm işaretleri, AniSkip.
Sözler internetten indirilmez. Ses tanımadan gelir, kullanıcı isterse kendi elindeki sözleri yapıştırıp zamanlara
eşletebilir.
"""

from __future__ import annotations

import json
import re
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import requests

from . import media as media_file
from .romaji import romanize
from .subs import Cue

OPENING, ENDING = "op", "ed"
NAMES = {OPENING: "Opening", ENDING: "Ending"}
SHORTEST, LONGEST = 40.0, 175.0  # saniye, uzun serilerde opening 150 saniyeyi bulabiliyor
ANISKIP = "https://api.aniskip.com/v2/skip-times"
KEEP_EPISODES = 24  # ses izi saklanan bölüm sayısı


@dataclass
class Section:
    """Videodaki bir şarkı. Süreler saniye."""
    start: float
    end: float
    kind: str
    found: str = ""  # nereden bulunduğu
    cues: list[Cue] = field(default_factory=list)  # önceki bölümden bilinen sözler


# --- yeri ---

_CHAPTER = {
    OPENING: re.compile(r"^\W*(?:op|opening|オープニング|主題歌)(?:\W|\d|$)|\bopening\b|\bop\s*\d*$", re.I),
    ENDING: re.compile(r"^\W*(?:ed|ending|エンディング)(?:\W|\d|$)|\bending\b|\bed\s*\d*$", re.I),
}


def from_chapters(path: str) -> list[Section]:
    """MKV bölüm işaretleri. Adı yazmıyorsa 90 saniyelik bölüm opening veya ending sayılır."""
    chapters, total = media_file.chapters(path)
    named, plain = {}, {}
    for start, end, title in chapters:
        length = end - start
        if not SHORTEST <= length <= LONGEST:
            continue
        kind = next((k for k, pattern in _CHAPTER.items() if pattern.search(title)), "")
        if kind:
            named.setdefault(kind, Section(start, end, kind, "videodaki bölüm işareti"))
        elif 85 <= length <= 95 and total:
            kind = OPENING if start < total / 2 else ENDING
            plain.setdefault(kind, Section(start, end, kind, "90 saniyelik bölüm işareti"))
    return list({**plain, **named}.values())


_EPISODE = [re.compile(p, re.I) for p in (
    r"S\d{1,2}\s*E(\d{1,4})\b", r"\b(?:ep?|episode|b[öo]l[üu]m)[\s._#-]*(\d{1,4})\b", r"\b(\d{1,4})\s*\.?\s*b[öo]l[üu]m",
    r"第(\d{1,4})話", r"\s-\s*(\d{1,4})(?:v\d)?(?=\s|$|[\[(._])", r"(?:^|[\s._])(\d{1,4})(?:v\d)?(?=\s*$|[\s._]*[\[(])")]


def episode_number(name: str) -> int | None:
    """Dosya adındaki bölüm sayısı: "[Grup] Ad - 07 [1080p]", "Ad S01E07", "7. Bölüm"."""
    name = re.sub(r"\[[^\]]*\]|\([^)]*\)", " [", name.replace("_", " "))  # grup adı, çözünürlük, sağlama
    name = re.sub(r"\b(?:\d{3,4}p|[xh]\.?26[45]|10\s?bit|(?:19|20)\d\d)\b", " ", name, flags=re.I)
    for pattern in _EPISODE:
        if m := pattern.search(name):
            return int(m.group(1))
    return None


def from_aniskip(mal: int, episode: int, length: float, http=requests) -> list[Section]:
    """İzleyicilerin işaretlediği zamanlar. Videonun süresi farklıysa zamanlar kaymış olabilir, kullanılmaz.

    Üstünde konuşma olan şarkılar ("mixed") istenmez, yoksa konuşmalar da şarkı sözü sayılırdı.
    """
    r = http.get(f"{ANISKIP}/{mal}/{episode}", timeout=15, params=[
        ("types[]", OPENING), ("types[]", ENDING), ("episodeLength", 0)])
    if r.status_code != 200:
        return []
    out = {}
    for item in r.json().get("results") or []:
        kind = str(item["skipType"])
        start, end = float(item["interval"]["startTime"]), float(item["interval"]["endTime"])
        if kind in NAMES and abs(float(item["episodeLength"]) - length) <= 4 and SHORTEST <= end - start <= LONGEST:
            out.setdefault(kind, Section(start, min(end, length), kind, "AniSkip"))
    return list(out.values())


# --- ses izi ---

_HOP, _SIZE = 2048, 8192  # 16 kHz'de 0,128 ve 0,512 saniye
STEP = _HOP / 16000


def fingerprint(audio: np.ndarray) -> np.ndarray:
    """Sesin 32 bitlik izleri, saniyede 7,8 tane. Aynı kayıt başka sıkıştırmayla da benzer iz verir."""
    if len(audio) < _SIZE:
        return np.zeros(0, np.uint32)
    edges = (np.geomspace(300, 3000, 34) * _SIZE / 16000).astype(int)
    window = np.hanning(_SIZE).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(audio, _SIZE)[::_HOP]
    bands = np.empty((len(frames), 33), np.float32)
    for i in range(0, len(frames), 512):
        power = np.abs(np.fft.rfft(frames[i:i + 512] * window, axis=1)) ** 2
        bands[i:i + 512] = np.log(np.add.reduceat(power[:, :edges[-1]], edges[:-1], axis=1) + 1e-9)
    slope = np.diff(bands, axis=1)
    change = np.diff(slope, axis=0, prepend=slope[:1])
    return ((change > 0) @ (1 << np.arange(32, dtype=np.uint64))).astype(np.uint32)


def _signs(prints: np.ndarray) -> np.ndarray:
    return ((prints[:, None] >> np.arange(32, dtype=np.uint32)) & 1).astype(np.float32) * 2 - 1


def common(a: np.ndarray, b: np.ndarray, least: float = SHORTEST) -> list[tuple[float, float, float]]:
    """İki bölümde aynı olan parçalar: (a'daki başlangıç, b'deki başlangıç, süre), saniye."""
    if min(len(a), len(b)) * STEP < least:
        return []
    x, y = _signs(a), _signs(b)
    size = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    score = np.fft.irfft((np.fft.rfft(x, size, axis=0).conj() * np.fft.rfft(y, size, axis=0)).sum(1), size)
    out: list[tuple[float, float, float]] = []
    for _ in range(4):  # opening ve ending farklı kaymalarda olabilir
        lag = int(np.argmax(score))
        score[max(0, lag - 3):lag + 4] = 0
        shift = lag if lag < len(b) else lag - size
        first = max(0, -shift)
        n = min(len(a) - first, len(b) - first - shift)
        if n * STEP < least:
            continue
        same = (x[first:first + n] * y[first + shift:first + shift + n]).mean(1)
        smooth = np.convolve(same, np.ones(31) / 31, "same") > 0.35
        for s, e in _runs(smooth):
            # Kenarlar 4 saniyelik ortalamayla bulanıktı, kısa pencereyle yerine oturtulur
            near = np.convolve(same[max(0, s - 20):e + 20], np.ones(5) / 5, "same") > 0.35
            inside = np.flatnonzero(near)
            if not len(inside):
                continue
            s, e = max(0, s - 20) + int(inside[0]), max(0, s - 20) + int(inside[-1]) + 1
            piece = ((first + s) * STEP, (first + shift + s) * STEP, (e - s) * STEP)
            if piece[2] >= least and not any(piece[0] < o[0] + o[2] and o[0] < piece[0] + piece[2] for o in out):
                out.append(piece)
    return sorted(out)


def _runs(flags: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate([[0], flags.astype(np.int8), [0]])))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


class Library:
    """Bölümlerin ses izleri ve düzeltilmiş şarkı sözleri. Sesin kendisi saklanmaz."""

    def __init__(self, folder: Path):
        self.folder = folder

    def _file(self, name: str) -> Path:
        return self.folder / (re.sub(r"[^\w.-]+", "_", name)[:120] + ".npz")

    def add(self, name: str, prints: np.ndarray, cues: list[Cue] = ()) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        songs = json.dumps([asdict(c) for c in cues if c.song], ensure_ascii=False)
        file = self._file(name)
        temp = file.with_suffix(".tmp")
        with temp.open("wb") as f:
            np.savez_compressed(f, prints=prints, songs=np.array(songs))
        temp.replace(file)
        for old in self._recent()[KEEP_EPISODES:]:
            old.unlink(missing_ok=True)

    def update(self, name: str, cues: list[Cue]) -> None:
        """Kullanıcının düzelttiği sözleri yazar. Ses izi yoksa (altyazı dosyası açılmışsa) bir şey yapmaz."""
        found = self._read(self._file(name))
        if found:
            self.add(name, found[0], cues)

    def _recent(self) -> list[Path]:
        return sorted(self.folder.glob("*.npz"), key=lambda p: -p.stat().st_mtime)

    @staticmethod
    def _read(file: Path) -> tuple[np.ndarray, list[Cue]] | None:
        try:
            with np.load(file) as data:
                return data["prints"], [Cue(**c) for c in json.loads(str(data["songs"]))]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def recall(self, name: str, prints: np.ndarray) -> list[Section]:
        """Önceki bölümlerle aynı olan şarkılar. Sözleri biliniyorsa zamanları kaydırılmış olarak gelir."""
        out: dict[str, Section] = {}
        total = len(prints) * STEP
        for file in self._recent()[:KEEP_EPISODES] if self.folder.is_dir() else []:
            saved = self._read(file) if file != self._file(name) else None
            for here, there, length in common(prints, saved[0]) if saved else []:
                shift = int(1000 * (here - there))
                known = [replace(c, start=c.start + shift, end=c.end + shift, event=-1) for c in saved[1]
                         if there - 1 <= c.start / 1000 and c.end / 1000 <= there + length + 1]
                if not known and not 60 <= length <= LONGEST:
                    continue
                kind = known[0].song if known else OPENING if here < total / 2 else ENDING
                start, end = here, here + length
                if known:  # aynı bölümün başka kopyasıysa ses baştan sona aynıdır, yalnızca şarkının çevresi alınır
                    known = [c for c in known if c.song == kind]
                    start, end = max(start, known[0].start / 1000 - 15), min(end, known[-1].end / 1000 + 15)
                section = Section(start, end, kind, "önceki bölümle aynı ses", known)
                if kind not in out or known and not out[kind].cues:
                    out[kind] = section
            if len(out) == 2 and all(s.cues for s in out.values()):
                break
        return list(out.values())


def find(path: str, audio: np.ndarray, library: Library | None, mal: int = 0, http=requests) -> list[Section]:
    """Bölümdeki şarkılar. Ses izini de kütüphaneye ekler."""
    name, length, out = Path(path).stem, len(audio) / 16000, {}
    if library:
        with suppress(OSError):  # klasöre yazılamıyorsa yalnızca bölümler arası hafıza eksik kalır
            prints = fingerprint(audio)
            out = {s.kind: s for s in library.recall(name, prints)}
            library.add(name, prints)
    known = {k for k, s in out.items() if s.cues}
    for source in (lambda: from_chapters(path), lambda: _online(name, mal, length, http)):
        for s in source():
            if s.kind not in known and not any(o.kind in known and s.start < o.end and o.start < s.end
                                               for o in out.values()):
                out[s.kind] = s
                known.add(s.kind)
        if len(known) == 2:
            break
    return sorted(out.values(), key=lambda s: s.start)


def _online(name: str, mal: int, length: float, http) -> list[Section]:
    episode = episode_number(name)
    if not mal or not episode:
        return []
    try:
        return from_aniskip(mal, episode, length, http)
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return []  # ek bir kolaylık, yanıt gelmezse iş aksamasın


# --- sözler ---

def make_cues(lines: list[tuple[int, int, str]], kind: str) -> list[Cue]:
    return [Cue(a, b, text, song=kind, romaji=romanize(text)) for a, b, text in lines]


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", romanize(text).lower())


def align(cues: list[Cue], lyrics: str) -> list[Cue]:
    """Kullanıcının yapıştırdığı sözleri, ses tanımanın bulduğu zamanlara oturtur.

    İkisi de Latin harfine çevrilip harf harf eşlenir. Böylece kanji, kana veya romaji yapıştırılabilir ve ses
    tanımanın yanlış duyduğu yerler zamanı bozmaz.
    """
    wanted = [line.strip() for line in lyrics.splitlines() if line.strip()]
    if not wanted or not cues:
        return cues
    heard, times = "", []  # duyulan her harfin zamanı
    for c in cues:
        text = _letters(c.source)
        times += [c.start + (c.end - c.start) * i / max(1, len(text)) for i in range(len(text))]
        heard += text
    letters = [_letters(line) for line in wanted]
    given = "".join(letters)
    at: dict[int, float] = {}
    for a, b, n in SequenceMatcher(None, given, heard, autojunk=False).get_matching_blocks():
        if n >= 2:
            at.update({a + i: times[b + i] for i in range(n)})
    first, last = cues[0].start, cues[-1].end
    if len(at) < 0.25 * len(given):
        raise ValueError("Sözler bu şarkıyla eşleşmedi. Yalnızca bölümde söylenen kısmı yapıştır.")
    known = sorted(at)
    clock = np.interp(range(len(given) + 1), [-1, *known, len(given)],
                      np.maximum.accumulate([first, *(at[i] for i in known), last]))
    out, i = [], 0
    for line, text in zip(wanted, letters):
        out.append((int(clock[i]), int(clock[min(len(given), i + len(text))]), line))
        i += len(text)
    kind = cues[0].song or OPENING
    for n, (a, b, line) in enumerate(out):  # satırlar birbirine değmesin, çok kısa kalmasın
        limit = out[n + 1][0] if n + 1 < len(out) else last + 1500
        out[n] = (a, max(a + 300, min(max(b, a + 1000), limit)), line)
    return make_cues(out, kind)
