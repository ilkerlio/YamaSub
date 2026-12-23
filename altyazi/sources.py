"""Topluluk verisi: X (Twitter) API, AniList forumu ve dosyadan içe aktarma.

Siteler taranmaz (scraping yok), yalnızca resmî API'ler ve kullanıcının kendi
dosyaları kullanılır. Kullanıcı adları hiç alınmaz.
"""

from __future__ import annotations

import csv
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import requests

X_URL = "https://api.x.com/2/tweets/search/recent"
ANILIST_URL = "https://graphql.anilist.co"
X_MIN, X_MAX, X_QUERY_LIMIT = 10, 100, 512


class SourceError(Exception):
    pass


@dataclass
class Post:
    text: str
    lang: str
    source: str
    url: str = ""


@dataclass
class Media:
    id: int
    titles: list[str]
    names: list[tuple[str, str]] = field(default_factory=list)  # (Latin, özgün)
    mal: int = 0  # MyAnimeList numarası, AniSkip bunu kullanıyor


# --- X ---------------------------------------------------------------------

def _quote(text: str) -> str:
    return '"' + re.sub(r'["\\]', " ", text).strip() + '"'


def x_query(variants: list[str], titles: list[str]) -> str:
    """Örnek: ("nakama" OR "yoldaş") ("One Piece") lang:tr -is:retweet"""
    suffix = " lang:tr -is:retweet"
    vs, ts = list(dict.fromkeys(variants)), list(dict.fromkeys(titles))
    while True:
        parts = ["(" + " OR ".join(map(_quote, group)) + ")" for group in (vs, ts) if group]
        query = " ".join(parts) + suffix
        if len(query) <= X_QUERY_LIMIT:
            return query
        if len(ts) > 1:
            ts.pop()
        elif len(vs) > 1:
            vs.pop()
        else:
            raise SourceError("Terim veya anime adı X araması için çok uzun.")


def x_plan(n_terms: int, budget: float, price: float) -> tuple[int, int]:
    """Bütçeyi aşmadan (aranacak terim sayısı, terim başına gönderi)."""
    affordable = int(budget / price + 1e-9) if price > 0 else X_MAX * n_terms
    if n_terms <= 0 or affordable < X_MIN:
        return 0, 0
    terms = min(n_terms, affordable // X_MIN)
    return terms, min(X_MAX, affordable // terms)


def x_search(query: str, token: str, limit: int, http=requests) -> list[Post]:
    r = http.get(X_URL, headers={"Authorization": f"Bearer {token}"}, timeout=30,
                 params={"query": query, "max_results": max(X_MIN, min(X_MAX, limit)),
                         "tweet.fields": "lang"})
    if r.status_code != 200:
        reason = {401: "token geçersiz", 402: "X hesabında kredi yok",
                  403: "bu token'ın arama izni yok", 429: "istek sınırı doldu, biraz bekle"}
        raise SourceError(f"X araması başarısız: {reason.get(r.status_code, f'HTTP {r.status_code}')}")
    return [Post(d["text"], d.get("lang", "tr"), "X", f"https://x.com/i/status/{d['id']}")
            for d in r.json().get("data", [])]


# --- AniList ---------------------------------------------------------------

MEDIA_QUERY = """
query ($search: String) {
  Media(search: $search, type: ANIME) {
    id
    idMal
    title { romaji english native }
    characters(sort: [FAVOURITES_DESC], perPage: 25) { nodes { name { full native } } }
  }
}"""

THREADS_QUERY = """
query ($media: Int) {
  Page(perPage: 8) {
    threads(mediaCategoryId: $media, sort: [REPLY_COUNT_DESC]) { id title body siteUrl }
  }
}"""

COMMENTS_QUERY = """
query ($thread: Int) {
  Page(perPage: 50) {
    threadComments(threadId: $thread, sort: [ID_DESC]) { comment siteUrl }
  }
}"""


def _anilist(query: str, variables: dict, http=requests, sleep=time.sleep) -> dict:
    for attempt in range(2):
        r = http.post(ANILIST_URL, json={"query": query, "variables": variables}, timeout=30)
        if r.status_code == 429 and attempt == 0:
            sleep(min(65, int(r.headers.get("Retry-After", 60)) + 1))
            continue
        break
    if r.status_code == 404:
        raise SourceError("Bu ad AniList'te bulunamadı. Romaji adıyla dene.")
    if r.status_code != 200:
        raise SourceError(f"AniList yanıt vermedi (HTTP {r.status_code}).")
    return r.json()["data"]


def anilist_media(title: str, http=requests) -> Media:
    m = _anilist(MEDIA_QUERY, {"search": title}, http)["Media"]
    titles = [t for t in (m["title"]["english"], m["title"]["romaji"], m["title"]["native"]) if t]
    names = [(n["name"]["full"] or "", n["name"]["native"] or "") for n in m["characters"]["nodes"]]
    return Media(m["id"], titles, names, m.get("idMal") or 0)


def _clean(text: str | None) -> str:
    text = re.sub(r"~!|!~|<[^>]+>|(?:img|youtube|webm)\d*%?\([^)]*\)", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def anilist_posts(media_id: int, http=requests, max_threads: int = 5,
                  cancelled: Callable[[], bool] = lambda: False) -> list[Post]:
    posts = []
    threads = _anilist(THREADS_QUERY, {"media": media_id}, http)["Page"]["threads"]
    for t in threads[:max_threads]:
        if cancelled():
            break
        posts.append(Post(_clean(f"{t['title']} {t['body'] or ''}"), "en", "AniList", t["siteUrl"] or ""))
        for c in _anilist(COMMENTS_QUERY, {"thread": t["id"]}, http)["Page"]["threadComments"]:
            posts.append(Post(_clean(c["comment"]), "en", "AniList", c["siteUrl"] or ""))
    return [p for p in posts if p.text]


# --- Dosyadan --------------------------------------------------------------

def import_file(path: str | Path) -> list[Post]:
    """.txt: gönderiler boş satırla ayrılır. .csv: 'text' veya 'metin' sütunu okunur."""
    path = Path(path)
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".csv":
        rows = csv.DictReader(raw.splitlines(keepends=True))
        col = next((c for c in rows.fieldnames or [] if c.strip().lower() in ("text", "metin")), None)
        if not col:
            raise SourceError("CSV dosyasında 'text' veya 'metin' adlı bir sütun olmalı.")
        texts = [r[col] or "" for r in rows]
    else:
        texts = re.split(r"\n\s*\n", raw.replace("\r\n", "\n"))
    return [Post(_clean(t), "tr", path.name) for t in texts if t.strip()]
