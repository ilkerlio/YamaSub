"""Terim seçimi: bir terimin hangi Türkçe karşılığı toplulukta daha çok kullanılıyor?

Karar LLM'e bırakılmaz. İki kanıt sayılır: izleyicilerin yazıları (her gönderide her karşılık en fazla
bir kez) ve eski Türkçe çeviriler (her çevirmenin bir oyu var). Kanıt azsa LLM önerisine dönülür.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache

from .sources import Post
from .subs import Cue

STRONG, MIXED, WEAK, MANUAL = "güçlü", "tartışmalı", "zayıf", "elle"

_FOLD = str.maketrans({"İ": "i", "I": "i", "ı": "i", "â": "a", "î": "i", "û": "u",
                       "Â": "a", "Î": "i", "Û": "u", "’": "'", "‘": "'"})
_SOFT = {"ç": "[çc]", "k": "[kğ]", "p": "[pb]", "t": "[td]"}
# Çoğul + iyelik + hâl + ek-fiil ekleri. Rastgele ek kabul edilmez: "büyü" ararken "büyük" sayılmasın.
TURKISH_SUFFIX = (r"(?:l[ae]r)?"
           r"(?:[iuü]?m[iuü]z|[iuü]?n[iuü]z|[iuü]?m|[iuü]n|s?[iuü])?"
           r"(?:y?[iuüae]|n[iuü]n?|[iuü]n|n?[dt][ae]n?|n[ae]|y?l[ae])?"
           r"(?:[dt][iuü]r(?:l[ae]r)?|y?[iuü][mz]|s[iuü]n(?:[iuü]z)?|y?[dt][iuü]|y?m[iuü]ş)?")


def fold(text: str) -> str:
    """Büyük/küçük harf, ı/i ve satır sonu farkını kaldırır."""
    return re.sub(r"\s+", " ", text.translate(_FOLD).lower())


@lru_cache(maxsize=2048)
def term_pattern(variant: str) -> re.Pattern:
    v = fold(variant.strip())
    if not v:
        return re.compile(r"(?!)")
    if not re.search(r"[a-zçğöşü]", v):  # Japonca vb.: kelime sınırı yok
        return re.compile(re.escape(v))
    stem, last = re.escape(v[:-1]), v[-1]
    soft = _SOFT.get(last)
    # Yumuşama yalnızca ünlüyle başlayan ek geldiğinde olur (kılıç -> kılıcı)
    tail = f"(?:{re.escape(last)}" + (f"|{soft}(?=[iuüae])" if soft else "") + ")"
    return re.compile(rf"(?<!\w){stem}{tail}(?:'\w+|{TURKISH_SUFFIX})(?!\w)")


def contains(text: str, variant: str) -> bool:
    return bool(term_pattern(variant).search(fold(text)))


@dataclass
class Term:
    source: str  # altyazıda geçtiği biçim
    variants: list[str]
    suggested: str = ""  # LLM önerisi, yalnızca kanıt zayıfsa kullanılır
    note: str = ""
    common: list[str] = field(default_factory=list)  # günlük dilde de geçen karşılıklar (ör. "abi")
    chosen: str = ""
    status: str = WEAK
    counts: dict[str, int] = field(default_factory=dict)  # Türkçe gönderiler
    foreign: dict[str, int] = field(default_factory=dict)  # diğer diller, sadece bilgi
    old: dict[str, int] = field(default_factory=dict)  # eski Türkçe çevirilerde geçiş sayısı
    examples: list[Post] = field(default_factory=list)
    saved: bool = False  # karar önceki bir bölümden geliyor

    @property
    def total(self) -> int:
        """Türkçe kanıtların toplamı."""
        return sum(self.counts.values()) + sum(self.old.values())

    def evidence(self, variant: str) -> int:
        return self.counts.get(variant, 0) + self.old.get(variant, 0)


def count_variants(variants: list[str], text: str) -> set[str]:
    """Metinde geçen karşılıklar. Uzun olan önce aranır, 'ruh gücü' ayrıca 'ruh' sayılmaz."""
    rest, found = fold(text), set()
    for v in sorted(variants, key=len, reverse=True):
        rest, n = term_pattern(v).subn(" \0 ", rest)
        if n:
            found.add(v)
    return found


class OldText:
    """Eski çeviriler, çevirmen başına tek metin olarak. Satır satır aramaktan çok daha hızlıdır."""

    def __init__(self, subs: list = ()):
        lines: dict[str, list[str]] = defaultdict(list)
        for sub in subs:
            lines[fold(sub.translator)] += sub.lines
        # Kopya dosyalar sayıyı şişirmesin. Ayraç, bir karşılığın iki satıra yayılmasını önler.
        self.texts = [fold(" ¦ ".join(dict.fromkeys(ls))) for ls in lines.values()]

    def count(self, variants: list[str]) -> list[dict[str, int]]:
        """Çevirmen başına {karşılık: geçiş sayısı}."""
        out = []
        for rest in self.texts:
            found = {}
            for v in sorted(variants, key=len, reverse=True):
                rest, found[v] = term_pattern(v).subn(" \0 ", rest)
            out.append(found)
        return out


def _shares(groups: list[dict[str, int]]) -> dict[str, float]:
    """Her grubun (çevirmen veya forumlar) oyu eşittir: çok yazan taraf sonucu tek başına belirlemesin."""
    groups = [g for g in groups if sum(g.values())]
    total: dict[str, float] = defaultdict(float)
    for g in groups:
        for v, n in g.items():
            total[v] += n / sum(g.values()) / len(groups)
    return total


def decide(term: Term, posts: list[Post], min_mentions: int = 5, old: OldText | None = None) -> None:
    """Kanıtları sayar ve karşılığı seçer. Elle seçilen ve önceki bölümden gelen karar korunur."""
    if term.saved and not posts and not (old and old.texts):
        return  # eldeki eski sayıları silme
    had_old = any(term.old.values())
    term.counts = dict.fromkeys(term.variants, 0)
    term.foreign = dict.fromkeys(term.variants, 0)
    term.examples = []
    seen: set[str] = set()
    for post in posts:
        key = re.sub(r"https?://\S+|\W+", " ", fold(post.text)).strip()
        if key in seen:  # kopyala-yapıştır gönderiler sonucu şişirmesin
            continue
        seen.add(key)
        found = count_variants(term.variants, post.text)
        bucket = term.counts if post.lang == "tr" else term.foreign
        for v in found:
            bucket[v] += 1
        if found and post.lang == "tr":
            term.examples.append(post)
    by_translator = old.count(term.variants) if old else []
    term.old = {v: sum(g[v] for g in by_translator) for v in term.variants} if by_translator else {}
    if term.status == MANUAL or (term.saved and (had_old or not any(term.old.values()))):
        return
    term.saved = False  # önceki karar eski çevirilere bakılmadan verilmişse bir kez yeniden değerlendirilir
    if term.total < min_mentions:
        term.status = WEAK
        term.chosen = term.suggested or (term.variants[0] if term.variants else term.source)
        return
    # İki kanıtın ağırlığı eşit, az veri olanınki daha düşük. Eşitlikte LLM önerisi öne geçer.
    score: dict[str, float] = defaultdict(float)
    # "arkadaş" gibi günlük sözler çeviride terimden bağımsız da geçer, bu yüzden yarım sayılır
    halved = [{v: n / 2 if v in term.common else n for v, n in g.items()} for g in by_translator]
    for groups in ([term.counts], halved):
        weight = min(1.0, sum(sum(g.values()) for g in groups) / (2 * min_mentions))
        for v, share in _shares(groups).items():
            score[v] += weight * share
    term.chosen = max(term.variants, key=lambda v: (round(score[v], 6), v == term.suggested))
    clear = score[term.chosen] / sum(score.values()) >= 0.6
    # "abi" gibi sözler terimden bağımsız da yazılır, sayısı tek başına güçlü kanıt değildir
    term.status = STRONG if clear and term.chosen not in term.common else MIXED


def consistency(cues: list[Cue], terms: list[Term], attr: str = "target") -> tuple[int, int, list[int]]:
    """(doğru, toplam, uymayan satırlar): terim geçen satırda seçilen karşılık kullanılmış mı?"""
    ok = total = 0
    bad: list[int] = []
    for i, cue in enumerate(cues):
        target = getattr(cue, attr)
        if not target or cue.song:
            continue
        for term in terms:
            if term.chosen and contains(cue.source, term.source):
                total += 1
                if contains(target, term.chosen):
                    ok += 1
                elif i not in bad:
                    bad.append(i)
    return ok, total, bad
