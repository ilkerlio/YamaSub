"""Ölçümler: ses tanıma hatası (CER), çeviri benzerliği (chrF) ve terim tutarlılığı.

Hazır bir paket yerine kısa ve okunur tutuldu, testlerde sacrebleu ile karşılaştırılır.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from .honorifics import Honorifics
from .llm import LLM
from .sources import Media
from .subs import Cue
from .terms import MANUAL, Term, consistency
from .translate import translate


def _speech_only(text: str) -> str:
    """Noktalama ve boşluk konuşmada duyulmaz, CER hesabına katılmaz."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def edit_distance(a: str, b: str) -> int:
    """Levenshtein: a'yı b yapmak için gereken en az ekleme, silme ve değiştirme."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def cer(reference: str, hypothesis: str) -> float:
    """Character Error Rate. Japoncada kelime sınırı olmadığı için WER yerine kullanılır."""
    ref, hyp = _speech_only(reference), _speech_only(hypothesis)
    return edit_distance(ref, hyp) / len(ref) if ref else float(bool(hyp))


def chrf(references: list[str], hypotheses: list[str], order: int = 6, beta: float = 2.0) -> float:
    """chrF2 (0-100). Türkçe gibi ek alan dillerde kelime tabanlı BLEU'dan daha uygundur."""
    totals = [[0, 0, 0] for _ in range(order)]  # referans, çeviri, ortak
    for ref, hyp in zip(references, hypotheses):
        ref, hyp = re.sub(r"\s", "", ref), re.sub(r"\s", "", hyp)
        for n in range(1, order + 1):
            r = Counter(ref[i:i + n] for i in range(len(ref) - n + 1))
            h = Counter(hyp[i:i + n] for i in range(len(hyp) - n + 1))
            t = totals[n - 1]
            t[0] += sum(r.values())
            t[1] += sum(h.values())
            t[2] += sum((r & h).values())
    used = [(c / h, c / r) for r, h, c in totals if r and h]
    if not used:
        return 0.0
    precision = sum(p for p, _ in used) / len(used)
    recall = sum(r for _, r in used) / len(used)
    if not precision + recall:
        return 0.0
    return 100 * (1 + beta ** 2) * precision * recall / (beta ** 2 * precision + recall)


def align(reference: list[Cue], cues: list[Cue], texts: list[str]) -> tuple[list[str], list[str]]:
    """Satırları zamana göre eşler. Her satır en çok örtüştüğü referans satırına gider."""
    out = [[] for _ in reference]
    for cue, text in zip(cues, texts):
        overlap = [min(cue.end, r.end) - max(cue.start, r.start) for r in reference]
        if overlap and max(overlap) > 0:
            out[overlap.index(max(overlap))].append(text)
    return [r.source for r in reference], [" ".join(x) for x in out]


@dataclass
class Arm:
    texts: list[str]
    ok: int
    total: int
    chrf: float | None = None


@dataclass
class Result:
    arms: dict[str, Arm] = field(default_factory=dict)
    tokens: int = 0


def compare(llm: LLM, cues: list[Cue], terms: list[Term], media: Media | None, title: str,
            progress: Callable[[int, str], None], cancelled: Callable[[], bool],
            reference: list[Cue] | None = None, extra: str = "", honorifics: Honorifics | None = None) -> Result:
    """Aynı bölümü sözlüksüz ve sözlüklü çevirir, tek fark sözlüktür."""
    llm.one_model = True  # iki çeviri farklı modellerle yapılırsa karşılaştırma anlamsız olur
    result, before = Result(), llm.tokens
    for step, (name, glossary) in enumerate((("Sözlüksüz", []), ("Sözlüklü", terms))):
        blank = [replace(c, target="") for c in cues]  # eski çeviri bağlama sızmasın
        done = translate(llm, blank, glossary, media, title,
                         lambda p, m, s=step, n=name: progress(s * 50 + p // 2, f"[{n}] {m}"), cancelled, extra=extra,
                         honorifics=honorifics)
        texts = [done.get(i, "") for i in range(len(cues))]
        for cue, text in zip(blank, texts):
            cue.target = text
        ok, total, _ = consistency(blank, terms)
        arm = Arm(texts, ok, total)
        if reference:
            arm.chrf = chrf(*align(reference, cues, texts))
        result.arms[name] = arm
    result.tokens = llm.tokens - before
    return result


def changed_by_community(terms: list[Term]) -> list[Term]:
    """Topluluk verisinin LLM önerisini değiştirdiği terimler."""
    return [t for t in terms if t.status != MANUAL and t.total and t.chosen != t.suggested]


def report(title: str, cues: list[Cue], terms: list[Term], result: Result, model: str,
           asr_cer: float | None = None) -> str:
    """CV ve README'ye kaynak olacak Markdown raporu."""
    def pct(arm: Arm) -> str:
        return f"%{100 * arm.ok / arm.total:.0f} ({arm.ok}/{arm.total})" if arm.total else "-"

    lines = [f"# Değerlendirme: {title or 'adsız bölüm'}", "",
             f"- Satır: {len(cues)}", f"- Terim: {len(terms)}", f"- LLM: {model}, {result.tokens} token"]
    if asr_cer is not None:
        lines.append(f"- Ses tanıma CER: %{100 * asr_cer:.1f}")
    has_reference = any(a.chrf is not None for a in result.arms.values())
    lines += ["", "| Çeviri | Terim tutarlılığı |" + (" chrF2 |" if has_reference else ""),
              "|---|---|" + ("---|" if has_reference else "")]
    for name, arm in result.arms.items():
        lines.append(f"| {name} | {pct(arm)} |" + (f" {arm.chrf:.1f} |" if arm.chrf is not None else ""))
    changed = changed_by_community(terms)
    judged = [t for t in terms if t.status != MANUAL and t.total]
    lines += ["", f"Topluluk verisi, kanıt bulunan {len(judged)} terimin {len(changed)} tanesinde LLM önerisini "
                  "değiştirdi.", "", "| Terim | LLM önerisi | Seçilen | Durum | Sayılar |", "|---|---|---|---|---|"]
    for t in terms:
        counts = ", ".join(f"{v} {n}" for v, n in sorted(t.counts.items(), key=lambda x: -x[1])) or "-"
        lines.append(f"| {t.source} | {t.suggested} | {t.chosen} | {t.status} | {counts} |")
    lines += ["", "Not: Terim tutarlılığı seçilen karşılığın kullanılma oranıdır, çevirinin genel kalitesini "
                  "ölçmez. LLM çıktısı her çalıştırmada biraz değişebilir; güvenilir bir sonuç için birkaç bölümde "
                  "ölç.", ""]
    return "\n".join(lines)
