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
VERSION = 1


@dataclass
class Project:
    doc: Document = field(default_factory=Document)
    terms: list[Term] = field(default_factory=list)
    title: str = ""
    media: Media | None = None
    path: str = ""  # açılan video veya altyazı


def save(project: Project, path: str | Path) -> None:
    doc = project.doc
    data = {
        "version": VERSION, "title": project.title, "path": project.path,
        "media": asdict(project.media) if project.media else None,
        "original": doc.original.to_string("ass") if doc.original else None,
        "cues": [asdict(c) for c in doc.cues],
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
            media = Media(media["id"], media["titles"], [tuple(n) for n in media["names"]])
        return Project(Document([Cue(**c) for c in data["cues"]], original),
                       [term_from_dict(t) for t in data["terms"]], data["title"], media, data["path"])
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError("Proje dosyası bozuk veya bu programa ait değil.") from exc
