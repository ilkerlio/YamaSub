"""Forum okuyucusu, üç site türünün yapısını taklit eden sahte sayfalarla denenir (internet gerekmez)."""
import json
import re

import pytest

from altyazi import config, forums, pipeline
from altyazi.subs import Cancelled
from altyazi.forums import SITES, Robots, matches, spread, title_keys
from altyazi.llm import LLM
from altyazi.sources import SourceError
from test_core import CUES, FakeHTTP, translator

DH, KR, TL = SITES


class Page:
    def __init__(self, text="", status=200, headers=None):
        self.text, self.status_code, self.headers = text, status, headers or {}

    def json(self):
        return json.loads(self.text)


def test_robots_rules():
    r = Robots("User-agent: kotubot\nDisallow: /\n\nUser-agent: *\nDisallow: /ara\nDisallow: /*?api_key*\n"
               "Disallow: /t/*/*.rss\nDisallow: /x/\nAllow: /x/acik\nDisallow: /son$\nCrawl-delay: 5\n")
    ok = lambda p: r.allows("https://a.com" + p)
    assert ok("/t/one-piece/991.json?page=2") and ok("/x/acik/1") and ok("/sonra") and ok("/")
    assert not any(map(ok, ("/ara?q=1", "/c?api_key=1", "/t/a/9.rss", "/x/b", "/son")))
    assert r.delay == 5
    assert not Robots("User-agent: AltyaziAsistani\nDisallow: /\n\nUser-agent: *\nAllow: /").allows("https://a.com/")
    assert not Robots("User-agent: a\nUser-agent: *\nDisallow: /").allows("https://a.com/")


def test_title_matching():
    keys = title_keys(["Jujutsu Kaisen Season 2", "Re:Zero", "BLEACH: Sennen Kessen-hen", "進撃の巨人", "K"])
    assert keys == [" jujutsu kaisen ", " re zero ", " bleach sennen kessen hen ", " bleach "]
    assert matches("[ANİME] JUJUTSU KAISEN | 3. Sezon", keys) and matches("Bleach'i nasıl buldunuz", keys)
    assert not matches("Jujutsu önerisi", keys) and not matches("Bleacher", keys)


def test_spread():
    assert spread(1, 5) == [1] and spread(3, 5) == [1, 2, 3]
    assert spread(376, 5)[0] == 1 and spread(376, 5)[-1] == 376 and len(spread(376, 5)) == 5


def dh_post(user, text):
    """Canlı sayfadaki düzen: article > aside (üye) + aside (tarih) + mesaj tablosu + imza tablosu."""
    return (f'<li><article><aside><a href="/profil/1">{user}</a> nakama rütbesi</aside><div><aside>03 Ekim</aside>'
            f'<table><tr><td>quote: eski nakama Alıntıları Göster <p>{text}</p><p>ikinci satır</p>'
            f'<div>&lt; Bu mesaj bu kişi tarafından değiştirildi nakama -- 2024 &gt;</div></td></tr></table>'
            f'<table><tr><td>_____________________________ nakama imzası</td></tr></table></div></article></li>')


def web(url, kw):
    assert "AltyaziAsistani" in kw["headers"]["User-Agent"]
    if url.endswith("/robots.txt"):
        return Page("User-agent: *\nDisallow: /ara\n")
    if "donanimhaber" in url:
        if "f460" in url:
            if url.endswith("f460"):
                return Page('<a href="/one-piece--111">One Piece</a><a href="/one-piece--111-9">9</a>'
                            '<a href="/naruto--222">Naruto</a><a href="/anime-manga--f460?sayfa=2">2</a>')
            return Page('<a href="/one-piece--111">One Piece</a>')  # aynı liste: durmalı
        n = int(re.search(r"--111(?:-(\d+))?$", url).group(1) or 1)
        return Page(f'<html><head><title>x</title></head><body><nav>nakama menü yazısı</nav><script>nakama()</script>'
                    f'{dh_post("Ali Veli", f"nakama güzel söz {n}")}<a href="/one-piece--111-3">son</a></body></html>')
    if "kayiprihtim" in url:
        if "/c/" in url:
            page = int(url.rsplit("=", 1)[1])
            topics = [{"id": 991, "slug": "one-piece", "title": "One Piece"}] if page == 0 else []
            return Page(json.dumps({"topic_list": {"topics": topics}}))
        n = int(url.rsplit("=", 1)[1])
        return Page(json.dumps({"posts_count": 41, "chunk_size": 20, "post_stream": {"posts": [
            {"cooked": f'<aside class="quote"><blockquote>eski nakama</blockquote></aside><p><a class="mention">@ali</a> '
                       f'yoldaş dedim {n}</p>'}]}}))
    if "etiketler/one-piece" in url:
        return Page('<a href="/sosyal/konu/one-piece-mi.76110/">One Piece mi One Pace mi?</a>'
                    '<a href="/sosyal/konu/one-piece-mi.76110/latest">dün</a>')
    if "/bolum/" in url:
        return Page("", 404)
    return Page('<article class="message"><a class="username">nakama</a><div class="bbWrapper">nakama kalsın'
                '<blockquote class="bbCodeBlock">nakama alıntı</blockquote></div></article>')


def test_reads_three_forum_types():
    waits = []
    http = FakeHTTP(web)
    result, warnings = forums.read_all(["One Piece"], None, http=http, sleep=waits.append)
    assert not warnings
    topics, posts = result["DonanımHaber"]
    texts = [p.text for p in posts]
    assert topics == ["One Piece"]
    assert [t for t in texts if "nakama" in t] == [f"nakama güzel söz {n} ikinci satır" for n in (1, 2, 3)]
    assert [p.text for p in result["Kayıp Rıhtım"][1]] == [f"yoldaş dedim {n}" for n in (1, 2, 3)]
    assert [p.text for p in result["Techolay"][1]] == ["nakama kalsın"]
    assert all(p.lang == "tr" and p.url.startswith("https://") for _, ps in result.values() for p in ps)
    robots = [u for _, u, _ in http.calls if u.endswith("robots.txt")]
    assert len(robots) == 3 and len(waits) == len(http.calls) - 3 and min(waits) >= 2


def test_unknown_layout_falls_back_to_text_blocks():
    html = '<form><nav>menü yazısı</nav><div>Ali</div><div>nakama iyi<br>söz</div><p>yoldaş da olur</p></form>'
    assert forums.html_texts(html) == ["nakama iyi söz", "yoldaş da olur"]


def test_topic_list_is_cached(tmp_path):
    cache = tmp_path / "k" / "konular.json"
    counts = []
    for _ in range(2):
        http = FakeHTTP(web)
        forums.read_all(["One Piece"], cache, http=http, sleep=lambda s: None)
        counts.append(sum("f460" in u or "/c/" in u for _, u, _ in http.calls))
    assert counts[0] > 0 and counts[1] == 0
    assert "nakama" not in cache.read_text(encoding="utf-8")  # yazılar diske inmez


@pytest.mark.parametrize("reply", [Page("", 403), Page("", 429), Page("dogrula", 200, {"cf-mitigated": "challenge"})])
def test_refusal_stops_that_site_only(reply):
    def handler(url, kw):
        return reply if "donanimhaber" in url and not url.endswith("robots.txt") else web(url, kw)
    http = FakeHTTP(handler)
    result, warnings = forums.read_all(["One Piece"], None, http=http, sleep=lambda s: None)
    assert "DonanımHaber" not in result and len(result) == 2 and len(warnings) == 1
    assert sum("donanimhaber" in u for _, u, _ in http.calls) == 2  # robots + tek deneme


def test_disallowed_and_foreign_urls_are_never_requested():
    http = FakeHTTP(lambda url, kw: Page("User-agent: *\nDisallow: /"))
    result, _ = forums.read_all(["One Piece"], None, http=http, sleep=lambda s: None)
    assert len(http.calls) == 3 and all(not posts for _, posts in result.values())
    with pytest.raises(SourceError):
        forums.Fetcher(DH, FakeHTTP(lambda *_: Page("", 500)))
    assert forums.Fetcher(DH, FakeHTTP(web), lambda s: None).get("https://baska.com/a") is None


def test_cancel():
    with pytest.raises(Cancelled):
        forums.read_all(["One Piece"], None, http=FakeHTTP(web), sleep=lambda s: None, cancelled=lambda: True)


def test_forum_posts_decide_terms(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    settings = config.Settings(use_anilist=False, min_mentions=3)
    reader = lambda names, cache, p, c: forums.read_all(names, cache, p, c, FakeHTTP(web), lambda s: None)
    ev = pipeline.research(CUES, "One Piece", None, [], [], settings, LLM("u", "m", "k", FakeHTTP(translator)), "",
                           lambda *_: None, lambda: False, forum_reader=reader)
    assert ev.terms[0].counts == {"nakama": 4, "yoldaş": 3} and ev.terms[0].chosen == "nakama"
    assert ev.topics["DonanımHaber"] == ["One Piece"] and ev.cost == 0 and not ev.warnings
