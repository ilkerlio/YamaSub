"""Türkçe anime forumlarını otomatik okur.

Kurallar: robots.txt'e uyulur, program kendini açıkça tanıtır, aynı siteye istekler
arasında beklenir ve site reddederse (403, 429, doğrulama sayfası) o site bırakılır.
Yazılar yalnızca bellekte sayılır, diske sadece konu başlıkları ve adresleri yazılır.

Yeni site eklemek için SITES listesine bir satır eklemek yeterlidir.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup, NavigableString

from .sources import Post, SourceError
from .subs import Cancelled
from .terms import fold

USER_AGENT = "AltyaziAsistani/1.0 (kisisel altyazi araci; terim sayimi)"
DELAY = 2.0  # aynı siteye iki istek arası, saniye
CATEGORY_PAGES = 8
TOPICS_PER_SITE = 4
PAGES_PER_TOPIC = 5
INDEX_HOURS = 24
_cache_lock = threading.Lock()


@dataclass(frozen=True)
class Site:
    name: str
    kind: str  # discourse | xenforo | dh
    category: str  # Anime / Manga bölümü
    tag: str = ""  # varsa etiket sayfası, {slug} anime adıyla değişir


SITES = [
    Site("DonanımHaber", "dh", "https://forum.donanimhaber.com/anime-manga--f460"),
    Site("Kayıp Rıhtım", "discourse", "https://forum.kayiprihtim.com/c/anime-manga/13"),
    Site("Techolay", "xenforo", "https://techolay.net/sosyal/bolum/anime-manga.178/",
         "https://techolay.net/sosyal/etiketler/{slug}/"),
]


# --- robots.txt ------------------------------------------------------------
# urllib.robotparser yol içindeki * ve $ işaretlerini desteklemediği için küçük bir sürümü burada.

class Robots:
    def __init__(self, text: str, agent: str = "altyaziasistani"):
        groups: dict[str, list[tuple[bool, str]]] = {}
        delays: dict[str, float] = {}
        names: list[str] = []
        in_rules = False
        for line in text.splitlines():
            key, sep, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if not sep:
                continue
            if key == "user-agent":
                if in_rules:
                    names, in_rules = [], False
                names.append(value.lower())
                groups.setdefault(value.lower(), [])
            elif key in ("allow", "disallow"):
                in_rules = True
                for n in names if value else []:
                    groups[n].append((key == "allow", value))
            elif key == "crawl-delay":
                in_rules = True
                try:
                    delays.update({n: float(value) for n in names})
                except ValueError:
                    pass
        name = agent if agent in groups else "*"
        self.rules = groups.get(name, [])
        self.delay = delays.get(name, 0.0)

    def allows(self, url: str) -> bool:
        parts = urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best = (-1, True)
        for allow, rule in self.rules:
            end = rule.endswith("$")
            pattern = ".*".join(map(re.escape, rule.rstrip("$").split("*"))) + ("$" if end else "")
            if re.match(pattern, path):
                best = max(best, (len(rule), allow))  # en uzun kural, eşitlikte izin kazanır
        return best[1]


class Fetcher:
    """Tek bir site için nazik istemci."""

    def __init__(self, site: Site, http=requests, sleep=time.sleep, cancelled: Callable[[], bool] = lambda: False):
        self.http, self.sleep, self.cancelled = http, sleep, cancelled
        parts = urlsplit(site.category)
        self.site, self.host = site, parts.netloc
        r = self._get(f"{parts.scheme}://{parts.netloc}/robots.txt")
        if r.status_code in (404, 410):
            self.robots = Robots("")
        elif r.status_code == 200:
            self.robots = Robots(r.text)
        else:
            raise SourceError(f"{site.name}: robots.txt okunamadı (HTTP {r.status_code}), site atlandı.")

    def _get(self, url: str):
        return self.http.get(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "tr"}, timeout=25)

    def get(self, url: str):
        """Sayfayı döner. robots.txt izin vermiyorsa ya da sayfa yoksa None döner."""
        if self.cancelled():
            raise Cancelled()
        if urlsplit(url).netloc != self.host or not self.robots.allows(url):
            return None
        self.sleep(max(DELAY, self.robots.delay))
        r = self._get(url)
        if r.status_code in (401, 403, 429, 503) or r.headers.get("cf-mitigated"):
            raise SourceError(f"{self.site.name}: site otomatik okumayı reddetti (HTTP {r.status_code}).")
        return r if r.status_code == 200 else None


# --- konu bulma ------------------------------------------------------------

def _words(text: str) -> str:
    return " " + re.sub(r"[\W_]+", " ", fold(text)).strip() + " "


def title_keys(titles: list[str]) -> list[str]:
    """Konu başlıklarında aranacak adlar. Sezon bilgisi atılır, alt başlıksız hâli de eklenir."""
    keys = []
    for t in titles:
        t = re.sub(r"\b(?:(?:2nd|3rd|\d+th|final) season|season \d+|\d+\. ?sezon|part \d+)\b.*", "", t, flags=re.I)
        for form in (t, t.split(":")[0]):
            key = _words(form)
            if len(key.strip()) >= 4 and re.search(r"[a-zçğöşü]", key) and key not in keys:
                keys.append(key)
    return keys


def matches(title: str, keys: list[str]) -> bool:
    text = _words(title)
    return any(k in text for k in keys)


_TOPIC = {"dh": re.compile(r"/[^/?#]*--(\d+)$"), "xenforo": re.compile(r"/konu/[^/?#]*?\.?(\d+)/?$")}


def _topics_from_html(site: Site, html: str, base: str) -> list[tuple[str, str]]:
    """Sayfadaki (başlık, adres) çiftleri."""
    out = {}
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        url = urljoin(base, a["href"]).split("#")[0]
        title = a.get_text(" ", strip=True)
        if title and _TOPIC[site.kind].search(url):
            if len(title) > len(out.get(url, "")):
                out[url] = title
    return [(t, u) for u, t in out.items()]


def _category_page(site: Site, n: int) -> str:
    if site.kind == "discourse":
        return f"{site.category}.json?page={n - 1}"
    if n == 1:
        return site.category
    return f"{site.category}?sayfa={n}" if site.kind == "dh" else f"{site.category}page-{n}"


def topic_index(site: Site, fetch: Fetcher, cache: Path | None) -> list[tuple[str, str]]:
    """Anime bölümündeki konular. Her aramada siteyi yormamak için bir gün saklanır."""
    data = {}
    if cache:
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            saved = data.get(site.category)
            if saved and time.time() - saved["time"] < INDEX_HOURS * 3600:
                return [tuple(t) for t in saved["topics"]]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            data = {}
    topics: dict[str, str] = {}
    for n in range(1, CATEGORY_PAGES + 1):
        url = _category_page(site, n)
        r = fetch.get(url)
        if r is None:
            break
        if site.kind == "discourse":
            root = "{0.scheme}://{0.netloc}".format(urlsplit(url))
            found = [(t["title"], f"{root}/t/{t['slug']}/{t['id']}")
                     for t in r.json().get("topic_list", {}).get("topics", [])]
        else:
            found = _topics_from_html(site, r.text, url)
        new = [(t, u) for t, u in found if u not in topics]
        if not new:  # son sayfadan sonrası
            break
        topics.update({u: t for t, u in new})
    result = [(t, u) for u, t in topics.items()]
    if cache and result:
        store_index(cache, site.category, result)
    return result


def store_index(cache: Path, key: str, topics: list[tuple[str, str]]) -> None:
    with _cache_lock:
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data[key] = {"time": time.time(), "topics": topics}
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass  # önbellek yazılamazsa program yine çalışır


# --- yazıları ayıklama ------------------------------------------------------

_DROP = ["script", "style", "noscript", "nav", "header", "footer", "aside", "blockquote",
         "button", "select", "textarea", "template", "svg"]
_BLOCK = {"p", "div", "li", "ul", "ol", "td", "tr", "table", "article", "section", "h1", "h2", "h3", "h4", "main"}


def _soup(html: str) -> BeautifulSoup:
    """Alıntı, menü, imza ve kullanıcı adlarından arındırılmış sayfa."""
    soup = BeautifulSoup(html, "html.parser")
    for el in soup(_DROP) + soup.select(".bbCodeBlock, a.mention, a.username, .message-signature"):
        if not el.decomposed:
            el.decompose()
    return soup


def _text(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ")).strip()


def _blocks(node) -> list[str]:
    """Metni blok etiketlerinden böler. Site tasarımı değişse de çalışması için sınıf adına bakmaz."""
    parts: list[str] = [""]

    def walk(el):
        for child in el.children:
            if type(child) is NavigableString:
                parts[-1] += str(child)
            elif getattr(child, "name", None):
                if child.name in _BLOCK:
                    parts.append("")
                    walk(child)
                    parts.append("")
                else:
                    parts[-1] += " " if child.name == "br" else ""
                    walk(child)

    walk(node)
    clean = (re.sub(r"https?://\S+", " ", p) for p in parts)
    return [t for t in (re.sub(r"\s+", " ", p).strip(" _-•") for p in clean) if " " in t]


_DH_NOISE = re.compile(r"quote:.*?Alıntıları Göster|<\s*Bu (?:mesaj|ileti)[^>]*>|_{5,}")


def html_texts(html: str) -> list[str]:
    """Sayfadaki mesaj metinleri. Alıntılar çıkarılır, aynı söz iki kez sayılmasın."""
    soup = _soup(html)
    bodies = soup.select("article.message .bbWrapper")  # XenForo
    if bodies:
        return [t for t in map(_text, bodies) if t]
    # DonanımHaber: her mesaj bir article, ilk tablo mesaj, sonraki tablo imza
    tables = [t for t in (a.find("table") for a in soup.select("li article")) if t]
    if tables:
        return [t for t in (_DH_NOISE.sub(" ", _text(b)).strip(" _") for b in tables) if t]
    return _blocks(soup.body or soup)


def spread(last: int, count: int) -> list[int]:
    """1..last arasından ilk ve son sayfa dahil eşit aralıklı sayfalar."""
    if last <= count:
        return list(range(1, last + 1))
    return sorted({round(1 + i * (last - 1) / (count - 1)) for i in range(count)})


def _read_topic(site: Site, url: str, fetch: Fetcher) -> list[Post]:
    posts: list[Post] = []

    def add(texts: list[str], link: str):
        posts.extend(Post(t[:2000], "tr", site.name, link) for t in texts)

    def page_url(n: int) -> str:
        if site.kind == "discourse":
            return f"{url}.json?page={n}"
        if n == 1:
            return url
        return f"{url}-{n}" if site.kind == "dh" else f"{url.rstrip('/')}/page-{n}"

    last = 1
    pages = [1]
    i = 0
    while i < len(pages):
        n = pages[i]
        i += 1
        r = fetch.get(page_url(n))
        if r is None:
            continue
        if site.kind == "discourse":
            data = r.json()
            add([_text(_soup(p["cooked"])) for p in data["post_stream"]["posts"]], url)
            last = -(-int(data.get("posts_count", 1)) // int(data.get("chunk_size") or 20))
        else:
            add(html_texts(r.text), page_url(n))
            if n == 1:
                pattern = re.escape(url) + r"-(\d+)" if site.kind == "dh" else r"page-(\d+)"
                links = (urljoin(url, a["href"]) for a in BeautifulSoup(r.text, "html.parser").find_all("a", href=True))
                found = [int(m.group(1)) for m in (re.search(pattern + r"/?(?:[?#].*)?$", x) for x in links) if m]
                last = max(found, default=1)
        if n == 1:
            pages = spread(last, PAGES_PER_TOPIC)
    return posts


def read_site(site: Site, keys: list[str], cache: Path | None, http=requests, sleep=time.sleep,
              cancelled: Callable[[], bool] = lambda: False) -> tuple[list[str], list[Post]]:
    """(okunan konu başlıkları, yazılar)"""
    fetch = Fetcher(site, http, sleep, cancelled)
    topics = []
    if site.tag and keys:
        url = site.tag.format(slug=keys[0].strip().replace(" ", "-"))
        r = fetch.get(url)
        if r is not None:
            topics += _topics_from_html(site, r.text, url)
    topics += topic_index(site, fetch, cache)
    chosen = {u: t for t, u in topics if matches(t, keys)}
    posts: list[Post] = []
    for url in list(chosen)[:TOPICS_PER_SITE]:
        posts += _read_topic(site, url, fetch)
    return list(chosen.values())[:TOPICS_PER_SITE], posts


def read_all(titles: list[str], cache: Path | None, progress: Callable[[int, str], None] = lambda *_: None,
             cancelled: Callable[[], bool] = lambda: False, http=requests, sleep=time.sleep,
             sites: list[Site] | None = None) -> tuple[dict[str, tuple[list[str], list[Post]]], list[str]]:
    """Siteleri aynı anda (her sitede tek sıra) okur. Bir sitenin hatası diğerlerini durdurmaz."""
    keys = title_keys(titles)
    sites = SITES if sites is None else sites
    if not keys:
        return {}, ["Forumlarda aramak için anime adını en az 4 harfle yaz."]
    result, warnings = {}, []
    with ThreadPoolExecutor(max_workers=len(sites)) as pool:
        jobs = {s: pool.submit(read_site, s, keys, cache, http, sleep, cancelled) for s in sites}
        for done, (site, job) in enumerate(jobs.items(), 1):
            try:
                result[site.name] = job.result()
            except Cancelled:
                raise
            except SourceError as exc:
                warnings.append(str(exc))
            except requests.RequestException:
                warnings.append(f"{site.name}: bağlantı kurulamadı.")
            except (KeyError, ValueError, TypeError, AttributeError) as exc:
                warnings.append(f"{site.name}: sayfa yapısı beklenenden farklı ({type(exc).__name__}).")
            progress(done * 100 // len(jobs), f"Forumlar okunuyor: {done}/{len(jobs)} site")
    return result, warnings
