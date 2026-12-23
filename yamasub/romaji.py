"""Japonca metni Latin harflerine çevirir (şarkı sözlerinin üst satırı için).

Kanjilerin okunuşunu Janome bulur, gerisi buradaki kurallardır. Uzun ünlüler harf harf yazılır (ou, ii),
çünkü anime altyazılarında alışılmış yazım budur ve süslü fontların çoğunda ō, ū harfleri yoktur.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_KANA = {
    "ア": "a", "イ": "i", "ウ": "u", "エ": "e", "オ": "o", "カ": "ka", "キ": "ki", "ク": "ku", "ケ": "ke", "コ": "ko",
    "サ": "sa", "シ": "shi", "ス": "su", "セ": "se", "ソ": "so", "タ": "ta", "チ": "chi", "ツ": "tsu", "テ": "te",
    "ト": "to", "ナ": "na", "ニ": "ni", "ヌ": "nu", "ネ": "ne", "ノ": "no", "ハ": "ha", "ヒ": "hi", "フ": "fu",
    "ヘ": "he", "ホ": "ho", "マ": "ma", "ミ": "mi", "ム": "mu", "メ": "me", "モ": "mo", "ヤ": "ya", "ユ": "yu",
    "ヨ": "yo", "ラ": "ra", "リ": "ri", "ル": "ru", "レ": "re", "ロ": "ro", "ワ": "wa", "ヰ": "i", "ヱ": "e",
    "ヲ": "wo", "ガ": "ga", "ギ": "gi", "グ": "gu", "ゲ": "ge", "ゴ": "go", "ザ": "za", "ジ": "ji", "ズ": "zu",
    "ゼ": "ze", "ゾ": "zo", "ダ": "da", "ヂ": "ji", "ヅ": "zu", "デ": "de", "ド": "do", "バ": "ba", "ビ": "bi",
    "ブ": "bu", "ベ": "be", "ボ": "bo", "パ": "pa", "ピ": "pi", "プ": "pu", "ペ": "pe", "ポ": "po", "ヴ": "vu",
}
_SMALL = {"ャ": "a", "ュ": "u", "ョ": "o", "ァ": "a", "ィ": "i", "ゥ": "u", "ェ": "e", "ォ": "o"}
# Küçük kananın kattığı ünlüden önce gelen ünsüz: キャ -> ky + a, シャ -> sh + a, ティ -> t + i
_GLIDE = {"シ": "sh", "チ": "ch", "ジ": "j", "ヂ": "j"}
_WIDE = {"フ": "f", "ヴ": "v", "ウ": "w", "ツ": "ts", "テ": "t", "デ": "d", "ト": "t", "ド": "d", "ク": "kw", "グ": "gw",
         "イ": "y", "ス": "s", "ズ": "z"}
_MARKS = str.maketrans({"、": ", ", "，": ", ", "。": " ", "！": "! ", "？": "? ", "…": "… ", "「": '"', "」": '"',
                        "『": '"', "』": '"', "・": " ", "〜": "", "～": "", "♪": " ", "　": " "})
# Sözlüğün parça parça okuduğu ama tek okunuşu olan yaygın sözcükler
_FIXED = {"一人": "ひとり", "二人": "ふたり", "独り": "ひとり", "一人一人": "ひとりひとり", "一日中": "いちにちじゅう",
          "何処": "どこ", "此処": "ここ", "其処": "そこ", "貴方": "あなた", "貴女": "あなた", "彼方": "かなた",
          "永久": "とわ", "永遠": "えいえん", "今日": "きょう", "明日": "あした", "昨日": "きのう", "何時か": "いつか",
          "何時も": "いつも", "何時までも": "いつまでも", "もう一度": "もう いちど"}
_TIED = {"て", "で", "ば", "ちゃ", "じゃ", "たって", "つつ", "ながら", "たり", "だり"}  # fiile bitişik yazılan bağlaçlar
_SHORT = {"てる", "でる", "ちゃう", "じゃう", "とく", "どく", "ちまう", "てく", "でく"}  # ている, てしまう kısaltmaları
_FIXED_RE = re.compile("|".join(sorted(_FIXED, key=len, reverse=True)))
_JAPANESE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff々]")


def has_japanese(text: str) -> bool:
    return bool(_JAPANESE.search(text))


# Romaji sözcük yalnızca Japonca hecelerden oluşur: ka, shi, kyo, n ve çift ünsüz
_SYLLABLES = {*_KANA.values(), *(c + v for c in ("ky", "gy", "ny", "hy", "by", "py", "my", "ry", "sh", "ch", "j")
                                 for v in "auo")} - {"vu"}
_ROMAJI = re.compile("(?:([kstpgdbzj])(?=\\1)|c(?=ch)|t(?=ch)|" + "|".join(sorted(_SYLLABLES, key=len, reverse=True))
                     + "|n'?)+")
# Hem Japonca hece dizisi hem İngilizce sözcük olanlar
_BOTH = {"i", "you", "in", "on", "me", "we", "be", "he", "she", "one", "are", "home", "take", "make", "so", "to", "do",
         "no", "a", "go", "here", "same", "more", "rain", "again", "side", "moon", "soon", "wake", "name", "game"}


def english(text: str) -> list[str]:
    """Metindeki İngilizce sözcükler. Japonca harfli satırda Latin yazılan her sözcük İngilizcedir."""
    words = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)*", _JAPANESE.sub(" ", text))
    return words if has_japanese(text) else [w for w in words if not _ROMAJI.fullmatch(w.lower())]


def only_english(text: str) -> bool:
    """Satır baştan sona İngilizce mi? Latin harfiyle yapıştırılmış Japonca sözleri İngilizce saymaz."""
    if has_japanese(text):
        return False
    words = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)*", text)
    foreign = english(text)
    return bool(foreign) and all(w in foreign or w.lower() in _BOTH for w in words)


def kana(text: str) -> str:
    """Kana dizisini Latin harfine çevirir."""
    text = "".join(chr(ord(c) + 96) if "ぁ" <= c <= "ゖ" else c for c in text)
    out, double, i = "", False, 0
    while i < len(text):
        c, after = text[i], text[i + 1:i + 2]
        i += 1
        if c == "ッ":
            double = True
            continue
        if c == "ン":
            # Sonra ünlü veya y gelirse ayrı okunur: kon'ya, kin'iro
            piece = "n'" if after and _KANA.get(after, "")[:1] in tuple("aiueoy") else "n"
        elif c == "ー":
            piece = next((v for v in reversed(out) if v in "aiueo"), "")
        elif c in _KANA:
            piece = _KANA[c]
            if after in _SMALL and after:
                vowel, i = _SMALL[after], i + 1
                if after in "ャュョ":
                    piece = _GLIDE.get(c) or piece[:-1] + "y"
                    piece = "fy" if c == "フ" else piece
                else:
                    piece = _GLIDE.get(c) or _WIDE.get(c)
                    if piece is None:  # アァ gibi uzatma
                        piece = _KANA[c]
                piece += vowel
        elif c in _SMALL:
            piece = _SMALL[c]
        else:
            piece = c
        if double:
            piece, double = (piece[0] if piece[:1].isalpha() and piece[0] not in "aiueo" else "") + piece, False
        out += piece
    return out


@lru_cache(maxsize=1)
def _tokenizer():
    from janome.tokenizer import Tokenizer

    return Tokenizer()


def _japanese_words(text: str) -> list[str]:
    """Metni sözcüklere ayırıp Latin harfiyle yazar. Fiil ekleri fiile, isim ekleri isme bitişir."""
    words: list[str] = []  # okunuşlar, en sonda çevrilir ki 行っ + た birleşince "itta" olsun
    kind = detail = surface = ""
    for t in _tokenizer().tokenize(text):
        before, before_detail, last = kind, detail, surface
        surface = t.surface
        kind, detail = t.part_of_speech.split(",")[:2]
        reading = t.reading if t.reading != "*" else surface
        if not surface.strip():
            kind = detail = surface = ""
            continue
        if kind == "助詞" and surface in ("は", "へ"):
            reading = "ワ" if surface == "は" else "エ"
        elif kind == "助詞" and len(surface) > 1 and surface.endswith("は"):  # には, では
            reading = reading[:-1] + "ワ"
        verbal = before in ("動詞", "形容詞", "助動詞")
        glue = (before == "接頭詞" or detail == "接尾" or detail == "数" == before_detail
                or kind == "助動詞" and (last == "ん" or verbal and t.base_form not in ("だ", "です", "らしい"))
                or verbal and surface in _TIED
                or verbal and detail == "非自立" and t.base_form in _SHORT
                # 笑い + 合える: て almadan bağlanan ikinci fiil
                or kind == before == "動詞" and detail == "非自立" and not last.endswith(("て", "で")))
        if glue and words:
            words[-1] += reading
        else:
            words.append(reading)
    return [kana(w) for w in words]


def romanize(text: str) -> str:
    """Satırı Latin harfleriyle yazar. İngilizce sözcüklere dokunmaz, baş harfi büyütür."""
    lines = [_line(part) for part in text.split("\n")]
    return "\n".join(x for x in lines if x)


def _line(text: str) -> str:
    text = unicodedata.normalize("NFKC", text.replace("…", "\ue000")).replace("\ue000", "…").translate(_MARKS)
    text = _FIXED_RE.sub(lambda m: f"\ue001{_FIXED[m.group()]}\ue001", text)
    out = []
    for part in re.split(r"(\ue001[^\ue001]*\ue001|[^\u3040-\u30ff\u4e00-\u9fff々]+)", text):
        if not part:
            continue
        if part.startswith("\ue001"):
            out.append(kana(part.strip("\ue001")))
        elif _JAPANESE.search(part):
            out += _japanese_words(part)
        else:
            out.append(part.strip())
    line = " ".join(x for x in out if x)
    line = re.sub(r"\s+([,!?…])", r"\1", re.sub(r"\s+", " ", line)).strip(" ,")
    line = re.sub(r'"\s*(.*?)\s*"', r'"\1"', line)
    return re.sub(r"[^\W\d_]", lambda m: m.group().upper(), line, count=1)
