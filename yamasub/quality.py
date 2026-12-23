"""Altyazı kalite kontrolü: okuma hızı, satır uzunluğu, eksik terim veya saygı eki, çevrilmemiş metin."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .honorifics import Honorifics
from .romaji import english, only_english
from .subs import Cue, dialog
from .terms import Term, contains

LINE_MAX = 42  # satır başına karakter
CPS_MAX = 21  # saniyede okunabilecek karakter
SONG_MAX = 56  # şarkı sözü tek satır kalsın diye daha uzun olabilir
FIXABLE = {"terim", "saygi", "dil", "hiz", "uzun", "kisi", "ingilizce"}  # LLM'e yeniden yazdırılarak düzelebilecekler
_CJK = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]")


@dataclass
class Issue:
    row: int
    code: str
    text: str


def cps(cue: Cue) -> float:
    letters = len(cue.target.replace("\n", ""))
    return letters / max(0.001, (cue.end - cue.start) / 1000)


def wrap(text: str, limit: int = LINE_MAX) -> str:
    """Uzun satırı ortaya yakın, mümkünse noktalamadan sonra ikiye böler."""
    if all(len(part) <= limit for part in text.split("\n")):
        return text
    if re.search(r"^\s*-", text, re.M) and "\n" in text:  # iki kişinin konuştuğu satır
        return text
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    spots = [m.start() for m in re.finditer(" ", flat)]
    if not spots:
        return flat

    def cost(i: int) -> float:
        longest = max(i, len(flat) - i - 1)
        after_punctuation = 6 if flat[i - 1] in ",.!?…;:" else 0
        return abs(i - len(flat) / 2) + max(0, longest - limit) * 5 - after_punctuation

    i = min(spots, key=cost)
    return flat[:i] + "\n" + flat[i + 1:]


def missing_terms(cue: Cue, terms: list[Term]) -> list[Term]:
    return [t for t in terms if t.chosen and contains(cue.source, t.source) and not contains(cue.target, t.chosen)]


def line_issues(cue: Cue, terms: list[Term], honorifics: Honorifics | None = None) -> list[tuple[str, str]]:
    """Tek satırın sorunları: (kod, açıklama). honorifics None ise saygı ekleri denetlenmez."""
    if cue.song and only_english(cue.source):
        return []
    if not cue.target.strip():
        return [("bos", "Çevrilmemiş")]
    # Şarkı sözü serbest çevrilir, terim ve saygı eki aranmaz
    out = [("terim", f"'{t.source}' için '{t.chosen}' kullanılmamış") for t in missing_terms(cue, terms) if not cue.song]
    if len(dialog(cue.source)) > 1 and len(dialog(cue.target)) != len(dialog(cue.source)):
        out.append(("kisi", "İki kişinin sözü ayrı satırlarda değil"))
    if cue.song:
        kept = cue.target.casefold()
        out += [("ingilizce", f"'{w}' çevrilmeden kalmalı") for w in english(cue.source) if w.casefold() not in kept]
    if honorifics and not cue.song:
        out += [("saygi", f"'{text}' için '-{romaji}' eki yazılmamış")
                for text, romaji in honorifics.missing(cue.source, cue.target)]
    if _CJK.search(cue.target):
        out.append(("dil", "Çeviride özgün dilden harf kalmış"))
    if cps(cue) > CPS_MAX:
        out.append(("hiz", f"Okumak için hızlı ({cps(cue):.0f} karakter/sn)"))
    lines = cue.target.split("\n")
    if len(lines) > 2 or any(len(x) > (SONG_MAX if cue.song else LINE_MAX) + 3 for x in lines):
        out.append(("uzun", "Satır çok uzun"))
    return out


def check(cues: list[Cue], terms: list[Term], honorifics: Honorifics | None = None) -> list[Issue]:
    """Tüm belge. Hiç çeviri yoksa boş döner, çünkü henüz kontrol edilecek bir şey yoktur."""
    if not any(c.target for c in cues):
        return []
    issues = []
    for i, cue in enumerate(cues):
        issues += [Issue(i, code, text) for code, text in line_issues(cue, terms, honorifics)]
        if i + 1 < len(cues) and cue.end > cues[i + 1].start + 40:
            issues.append(Issue(i, "zaman", "Sonraki satırla zamanı çakışıyor"))
    return issues
