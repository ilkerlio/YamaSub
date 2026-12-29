"""Proje dosyası (.altyazi): satırlar, çeviri, terimler ve video yolu tek JSON'da."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pysubs2

from .glossary import term_from_dict, term_to_dict
from .sources import Media
from .subs import Cue, Document
from .terms import Term

EXT = ".altyazi"
VERSION = 3  # 3: konuşmacı, üslup, sahne yazıları ve proje içi karakter profilleri


@dataclass
class Project:
    doc: Document = field(default_factory=Document)
    terms: list[Term] = field(default_factory=list)
    title: str = ""
    media: Media | None = None
    path: str = ""  # açılan video veya altyazı
    version: int = VERSION  # 1 ise ses, 1.4.0 öncesindeki zayıf ses tanımayla dinlenmiş


def save(project: Project, path: str | Path) -> None:
    doc = project.doc
    data = {
        "version": VERSION, "title": project.title, "path": project.path,
        "media": asdict(project.media) if project.media else None,
        "original": doc.original.to_string("ass") if doc.original else None,
        "cues": [asdict(c) for c in doc.cues], "gaps": doc.gaps, "profiles": doc.profiles,
        "terms": [term_to_dict(t) for t in project.terms],
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def load(path: str | Path) -> Project:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data["version"] > VERSION:
            raise ValueError("Bu proje programın daha yeni bir sürümüyle kaydedilmiş.")
        original = pysubs2.SSAFile.from_string(data["original"], format_="ass") if data["original"] else None
        media = data["media"]
        if media:
            media = Media(media["id"], media["titles"], [tuple(n) for n in media["names"]], media.get("mal", 0))
        return Project(Document([Cue(**c) for c in data["cues"]], original,
                                [tuple(g) for g in data.get("gaps", [])], data.get("profiles", {})),
                       [term_from_dict(t) for t in data["terms"]], data["title"], media, data["path"], data["version"])
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError("Proje dosyası bozuk veya bu programa ait değil.") from exc
