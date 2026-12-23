"""Arayüzden bağımsız iş adımları: dosyadan satır çıkarma, terim araştırma, çeviri."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

import requests

from . import asr, config, forums, honorifics, oldsubs, project, songs, sources, subs
from . import media as media_file
from .config import Settings
from .glossary import Glossary, series_key
from .llm import LLM
from .sources import Media, Post, SourceError
from .subs import Cancelled, Cue, Document
from .terms import MANUAL, OldText, Term, contains, decide
from .translate import discover_terms, translate

Progress = Callable[[int, str], None]
Cancel = Callable[[], bool]
_forum_memory: dict[tuple, tuple[float, dict]] = {}  # aynı oturumda aynı serinin ikinci bölümü için
MEMORY_SECONDS = 3600


@dataclass
class Evidence:
    media: Media | None = None
    terms: list[Term] = field(default_factory=list)
    posts: dict[str, int] = field(default_factory=dict)  # kaynak -> yazı sayısı
    topics: dict[str, list[str]] = field(default_factory=dict)  # site -> okunan konular
    old: dict[str, int] = field(default_factory=dict)  # eski çevirinin çevirmeni -> satır sayısı
    cost: float = 0.0
    warnings: list[str] = field(default_factory=list)


def hotwords(media: Media | None) -> str:
    """Karakter adlarını Whisper'a ipucu olarak verir."""
    names = [native or latin for latin, native in (media.names if media else [])]
    return " ".join(n for n in names if n)[:200]


def find_media(title: str, http=requests) -> tuple[Media | None, str]:
    if not title:
        return None, ""
    try:
        return sources.anilist_media(title, http), ""
    except (SourceError, requests.RequestException) as exc:
        return None, f"AniList: {exc if isinstance(exc, SourceError) else 'bağlantı kurulamadı'}"


def open_document(path: Path, settings: Settings, title: str, media: Media | None, progress: Progress,
                  cancelled: Cancel, embedded: media_file.Track | None = None) -> tuple[Media | None, Document]:
    """Altyazıyı okur. Videoda önce gömülü altyazıya (istendiyse), yoksa ses tanımaya gider."""
    if path.suffix.lower() in subs.SUB_EXTS:
        return media, subs.load(path)
    if embedded is None and settings.prefer_embedded:
        found = [t for t in media_file.text_subtitles(media_file.probe(str(path))) if t.language not in ("tr", "tur")]
        embedded = found[0] if found else None
    if embedded is not None:
        progress(10, "Videodaki altyazı okunuyor…")
        return media, media_file.extract_subtitle(str(path), embedded)
    with_songs = settings.songs and settings.audio_language in ("ja", "")
    if (settings.name_hints or with_songs) and not media and settings.use_anilist and title:
        progress(0, "Anime bilgisi alınıyor…")
        media, _ = find_media(title)
    hints = hotwords(media) if settings.name_hints else ""

    def find_songs(audio):
        if not with_songs:
            return []
        return songs.find(str(path), audio, songs.Library(config.songs_path()), media.mal if media else 0)
    return media, asr.transcribe(str(path), settings.whisper_model, settings.audio_language, hints, progress,
                                 cancelled, find_songs)


def notes(doc: Document) -> str:
    """Ses tanımanın bulduğu şarkılar ve yazıya dökemediği yerler, tek cümleyle."""
    kinds = [songs.NAMES[k] for k in dict.fromkeys(c.song for c in doc.cues if c.song)]
    text = f"{' ve '.join(kinds)} bulundu. " if kinds else ""
    if doc.gaps:
        places = ", ".join(subs.format_time(a)[:-2] for a, _ in doc.gaps[:4])
        text += f"{len(doc.gaps)} yerde ses var ama yazı çıkmadı ({places}{'…' if len(doc.gaps) > 4 else ''})."
    return text.strip()


def remember_songs(path: Path | None, cues: list[Cue]) -> None:
    """Düzeltilmiş şarkı sözlerini saklar, sonraki bölümlerde aynı şarkı hazır gelir."""
    if path and path.suffix.lower() in subs.MEDIA_EXTS:
        with suppress(OSError):
            songs.Library(config.songs_path()).update(path.stem, cues)


def x_estimate(settings: Settings, token: str) -> float:
    """Bir terim araması çalıştırılırsa X'e ödenebilecek en yüksek tutar."""
    if not (settings.use_x and token):
        return 0.0
    n, per = sources.x_plan(settings.max_terms, settings.x_budget_usd, settings.x_price_per_post)
    return n * per * settings.x_price_per_post


def _read_forums(names: list[str], reader, progress: Progress, cancelled: Cancel) -> tuple[dict, list[str]]:
    key = tuple(names)
    saved = _forum_memory.get(key)
    if saved and time.monotonic() - saved[0] < MEMORY_SECONDS:
        return saved[1], []
    found, warnings = reader(names, config.topic_cache_path(), progress, cancelled)
    if found and not warnings:
        _forum_memory[key] = (time.monotonic(), found)
    return found, warnings


def research(cues: list[Cue], title: str, media: Media | None, imported: list[Post], current: list[Term],
             settings: Settings, llm: LLM, x_token: str, progress: Progress, cancelled: Cancel,
             http=requests, forum_reader=forums.read_all, glossary: Glossary | None = None,
             library: oldsubs.Library | None = None, anisub_token: str = "") -> Evidence:
    """Terimleri bulur, topluluk verisini toplar ve karşılıkları seçer."""
    ev = Evidence(media=media)
    english: list[Post] = []
    if settings.use_anilist and title:
        progress(3, "AniList okunuyor…")
        if not ev.media:
            ev.media, warning = find_media(title, http)
            if warning:
                ev.warnings.append(warning)
        if ev.media:
            try:
                english = sources.anilist_posts(ev.media.id, http, cancelled=cancelled)
            except (SourceError, requests.RequestException):
                ev.warnings.append("AniList forumu okunamadı.")
        ev.posts["AniList"] = len(english)
    turkish: list[Post] = []
    names = list(dict.fromkeys(([title] if title else []) + (ev.media.titles if ev.media else [])))
    if settings.use_forums and names:
        progress(10, "Türkçe forumlar okunuyor (1-2 dakika sürebilir)…")
        found_posts, warnings = _read_forums(names, forum_reader, lambda p, m: progress(10 + p * 25 // 100, m),
                                             cancelled)
        ev.warnings += warnings
        for site, (topics, posts) in found_posts.items():
            ev.topics[site], ev.posts[site] = topics, len(posts)
            turkish += posts
        if found_posts and not turkish:
            ev.warnings.append("Türkçe forumlarda bu anime için konu bulunamadı. Adın başka yazımını dene.")
    if imported:
        ev.posts["Dosya"] = len(imported)
    old: list[oldsubs.OldSub] = []
    if settings.use_old_subs:
        keys = [series_key(ev.media, title), series_key(None, title)]
        old, warnings = oldsubs.collect(library, keys, names, ev.media, anisub_token,
                                        lambda p, m: progress(35 + p * 3 // 100, m), cancelled, http)
        ev.warnings += warnings
        for sub in old:
            ev.old[sub.translator] = ev.old.get(sub.translator, 0) + len(sub.lines)
    old_text = OldText(old)

    # Elle seçilenler her zaman, serinin önceki kararları ise bu bölümde geçiyorsa korunur
    kept = [t for t in current if t.status == MANUAL]
    taken = {t.source for t in kept}
    if glossary:
        saved = honorifics.active_terms(glossary.terms(series_key(ev.media, title)), settings.honorifics)
        kept += [t for t in saved
                 if t.source not in taken and any(contains(c.source, t.source) for c in cues)]
    progress(38, "Tartışmalı terimler aranıyor…")
    found = discover_terms(llm, cues, title, turkish + imported + english, settings.max_terms, kept,
                           settings.honorifics, oldsubs.phrases(old, [n for n, _ in ev.media.names] if ev.media else []))
    found = honorifics.active_terms(found, settings.honorifics)
    ev.terms = kept + found

    x_posts: dict[str, list[Post]] = {}
    if settings.use_x and x_token and found:
        count, per = sources.x_plan(len(found), settings.x_budget_usd, settings.x_price_per_post)
        if count < len(found):
            ev.warnings.append(f"X bütçesi {len(found)} terimin {count} tanesine yetti.")
        for i, term in enumerate(found[:count]):
            if cancelled():
                raise Cancelled()
            progress(45 + 50 * i // count, f"X'te aranıyor: {term.source}")
            try:
                got = sources.x_search(sources.x_query(term.variants, names[:3]), x_token, per, http)
            except (SourceError, requests.RequestException) as exc:
                ev.warnings.append(str(exc) if isinstance(exc, SourceError) else "X'e bağlanılamadı.")
                break
            x_posts[term.source] = got
            ev.cost += len(got) * settings.x_price_per_post
        ev.posts["X"] = sum(map(len, x_posts.values()))

    for term in ev.terms:
        decide(term, x_posts.get(term.source, []) + turkish + imported + english, settings.min_mentions,
               old_text)
    if glossary:
        glossary.update(series_key(ev.media, title), title, ev.terms)
    progress(100, "Terimler hazır.")
    return ev


def _draft(path: Path) -> project.Project | None:
    try:
        saved = project.load(path)
    except (OSError, ValueError):
        return None
    return saved if saved.version == project.VERSION else None  # eski sürümün eksik dinlediği bölüm yeniden dinlenir


def process_file(path: Path, title: str, settings: Settings, llm: LLM, x_token: str, glossary: Glossary | None,
                 progress: Progress, cancelled: Cancel, media: Media | None = None,
                 library: oldsubs.Library | None = None, anisub_token: str = "") -> tuple[Path, Document, Evidence]:
    """Bir bölümü baştan sona işler ve Türkçe altyazıyı videonun yanına yazar.

    İş yarıda kalırsa (kota, bağlantı, durdurma) ses tanıma sonucu ve gelen satırlar "ad.yarim.altyazi"
    dosyasında saklanır. Sonraki deneme oradan sürer.
    """
    draft = path.with_name(f"{path.stem}.yarim{project.EXT}")
    ev = Evidence(media=media)
    if saved := _draft(draft):
        doc = saved.doc
        if saved.title == title:
            ev = Evidence(terms=saved.terms, media=saved.media or media)
    else:
        media, doc = open_document(path, settings, title, media, lambda p, m: progress(p * 50 // 100, m), cancelled)
        ev.media = media
    if not doc.cues:
        raise ValueError("Konuşma bulunamadı.")

    def keep(lines: dict[int, str]) -> None:
        for i, text in lines.items():
            doc.cues[i].target = text

    try:
        if not ev.terms:
            ev = research(doc.cues, title, ev.media, [], [], settings, llm, x_token,
                          lambda p, m: progress(50 + p * 15 // 100, m), cancelled, glossary=glossary,
                          library=library, anisub_token=anisub_token)
        earlier = {i: c.target for i, c in enumerate(doc.cues) if c.target}
        translate(llm, doc.cues, ev.terms, ev.media, title, lambda p, m: progress(65 + p * 35 // 100, m), cancelled,
                  only=[i for i in range(len(doc.cues)) if i not in earlier], earlier=earlier, on_batch=keep,
                  extra=settings.extra_prompt,
                  honorifics=honorifics.build(settings.honorifics, ev.media.names if ev.media else (), ev.terms))
    except BaseException:  # Ctrl+C dahil
        with suppress(OSError):
            project.save(project.Project(doc, ev.terms, title, ev.media, str(path)), draft)
        raise
    ext = path.suffix.lower() if path.suffix.lower() in subs.SUB_EXTS else f".{settings.subtitle_format}"
    out = path.with_name(f"{path.stem}.tr{ext}")
    subs.save(doc, out, settings.bilingual, settings.look())
    remember_songs(path, doc.cues)
    draft.unlink(missing_ok=True)
    return out, doc, ev
