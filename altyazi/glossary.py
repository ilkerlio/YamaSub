"""Seri sözlüğü: bir bölümde verilen terim kararları sonraki bölümlerde de kullanılır.

Yalnızca kararlar ve sayılar saklanır, forum yazıları saklanmaz.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .sources import Media
from .terms import MANUAL, WEAK, Term, fold

_FIELDS = ("source", "variants", "suggested", "note", "common", "chosen", "status", "counts", "foreign", "old")


def term_to_dict(term: Term) -> dict:
    return {f: getattr(term, f) for f in _FIELDS}


def term_from_dict(raw: dict) -> Term:
    return Term(**{f: raw[f] for f in _FIELDS if f in raw})


def series_key(media: Media | None, title: str) -> str:
    return f"anilist:{media.id}" if media else fold(title.strip())


class Glossary:
    def __init__(self, path: Path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.data: dict[str, dict] = data if isinstance(data, dict) else {}

    def terms(self, key: str) -> list[Term]:
        """Serinin kesinleşmiş terimleri. Zayıf kanıtlı olanlar her bölümde yeniden araştırılır."""
        out = []
        for raw in self.data.get(key, {}).get("terms", {}).values():
            try:
                term = term_from_dict(raw)
            except (TypeError, AttributeError):
                continue
            if term.status != WEAK and term.chosen:
                term.saved = True
                out.append(term)
        return out

    def update(self, key: str, title: str, terms: list[Term]) -> None:
        if not key:
            return
        series = self.data.setdefault(key, {"title": title, "terms": {}})
        series["title"] = title or series.get("title", "")
        for t in terms:
            series["terms"][t.source] = term_to_dict(t)
        self._write()

    def remove(self, key: str, source: str) -> None:
        if self.data.get(key, {}).get("terms", {}).pop(source, None):
            self._write()

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")  # yarıda kesilirse eski dosya bozulmasın
        temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)


def export_csv(terms: list[Term], path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["terim", "karşılık", "durum", "sayılar", "eski çeviriler", "not"])
        for t in terms:
            counts, old = (", ".join(f"{v}: {n}" for v, n in sorted(c.items(), key=lambda x: -x[1]))
                           for c in (t.counts, t.old))
            w.writerow([t.source, t.chosen, t.status, counts, old, t.note])


def import_csv(path: str | Path) -> list[Term]:
    """En az 'terim' ve 'karşılık' sütunları olan CSV. Gelen terimler elle seçilmiş sayılır."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = csv.DictReader(f)
        if not {"terim", "karşılık"} <= set(rows.fieldnames or []):
            raise ValueError("CSV dosyasında 'terim' ve 'karşılık' sütunları olmalı.")
        return [Term(r["terim"].strip(), [r["karşılık"].strip()], r["karşılık"].strip(), (r.get("not") or "").strip(),
                     chosen=r["karşılık"].strip(), status=MANUAL)
                for r in rows if (r["terim"] or "").strip() and (r["karşılık"] or "").strip()]
