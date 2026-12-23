"""Japonca saygı ekleri (-san, -kun, -sama…): özgün satırda bulur, çeviride korunduğunu denetler.

Her さん saygı eki değildir: たくさん "çok", ちゃんと "düzgünce", 行くんだ "gidiyorum" demektir.
Bu yüzden ek yalnızca öncesinde bir kişi adı varsa sayılır. Emin olunamayan yerde uyarı verilmez,
çünkü yanlış uyarı doğru bir çeviriyi bozdurabilir.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from .terms import MANUAL, TURKISH_SUFFIX, Term, fold

SUFFIXES = {
    "さん": "san", "ちゃん": "chan", "くん": "kun", "君": "kun", "様": "sama", "さま": "sama", "殿": "dono",
    "たん": "tan", "先輩": "senpai", "先生": "sensei",
    "兄さん": "niisan", "兄ちゃん": "niichan", "兄様": "niisama",
    "姉さん": "neesan", "姉ちゃん": "neechan", "姉様": "neesama",
}
_LATIN = set(SUFFIXES.values())
_ANY = re.compile("|".join(sorted(SUFFIXES, key=len, reverse=True)))

# Ekten hemen sonra bunlar gelirse sözcük başka bir şeydir
_OTHER_WORD = {
    "さん": r"ざん|ぜん|じゅう|ぽ|せい",  # さんざん "fena hâlde", さんぽ "yürüyüş"
    "ちゃん": r"と",  # ちゃんと "düzgünce"
    "くん": r"[だでじすのな]|か(?!ら)",  # 行くんだ, 行くんです
    "様": r"[子々式相態変]",  # 様子 "durum", 様々 "çeşitli"
    "殿": r"[下様方堂]",
    "君": r"[主臨子]",  # 君主 "hükümdar", 君子 "beyefendi"
    "さま": r"ざま|よ",  # さまざま "çeşitli"
    "先輩": r"後輩|風",
    "先生": r"方",
}

# Ekten hemen önce bunlar gelirse sözcük başka bir şeydir: 同様 "benzer", 仕様 "özellik", 赤ちゃん "bebek"
_OTHER_BEFORE = {"様": "[同模仕多異有]", "ちゃん": "赤", "さん": "皆", "君": "[諸細両妻姫暴若]"}

_KATAKANA_END = re.compile(r"[ァ-ヴー]{2,}$")
_KANJI_END = re.compile(r"[一-鿿々]{2,}$")
# Bunlar kişi adı değil: meslek, akrabalık, unvan, hayvan ve seslenme sözleri
_NOT_NAME_KATAKANA = re.compile(
    r"(?:コック|パパ|ママ|ボス|オーナー|マスター|メイド|ナース|ファン|サンタ|ヘイ|オイ|ハイ|アンタ|オマエ|オレ|ボク|"
    r"ワタシ|アイツ|コイツ|ソイツ|ミンナ|キミ|オヤジ|オジ|オバ|オカア|オトウ|オニイ|オネエ|ウサギ|クマ|ネコ|イヌ|ゾウ|"
    r"サル|キツネ|カエル|ライオン|パンダ|リーダー|スタッフ|モデル|アイドル|ヒーロー|プロデューサー|マネージャー|"
    r"エンジニア|メンバー|パートナー|クライアント|ゲスト|ユーザー|ドライバー|ガイド|レディ|ガール|ボーイ|ウェイター|"
    r"ウェイトレス|コーチ|キャプテン|シェフ|バイト|ホスト|ホステス|チーム|グループ|メーカー|ハンター|プレイヤー|ギルド|"
    r"モンスター|スライム|ゴブリン|エルフ|ドラゴン|ドワーフ|シスター|プリンセス|ナイト|サムライ|ニンジャ)$")
_NOT_NAME_KANJI = re.compile("(?:" + "|".join((
    "[者員師官使客婦嬢坊父母兄姉弟妹娘爺婆嫁奥皆僕俺私君彼誰奴帝后軍族隊王主家親]",
    "(?<!伊)達", "(?<![土守古関神熊])屋",  # 伊達 ve 土屋 soyadı, 友達 ve 花屋 değil
    "[隊社船団店部課係市村町校院会所局班組署艦機総議館園室駅番族塾里]長",
    "[騎武力戦兵護剣紳博同転縦闘]士", "[転選歌助騎相]手", "[女死水海雷風鬼魔竜龍護病]神", "[大武中少女主名]将",
    "[以地屋目年父母兄姉]上", "[陛殿閣部配手以地年目]下", "[親奥両味行仕一夕地彼先双]方", "[家以案国市身]内", "[以意海案]外",
    "[人仲時週年期世民空瞬昼夜]間", "[途最連夢背日世]中", "[人夫稲]妻", "[丈農漁水工]夫",
    "[配役病犯悪美達巨新大知友恋他個本当住職軍商芸外老隣詩旅村狩仙変凡番証成]人",
    "[巫魔少彼美長次三幼処悪聖侍老天雪]女", "[息王皇弟迷双女男様調太獅]子", "[学徒級校試]生", "生徒",
    "[一二三四五六七八九十百千何数0-9][人名回度月日年時分]", "[今昨明毎先後翌当平休本同]日", "[今来先毎正]月",
    "[今去来昨毎少青中老]年", "[今当同毎臨常]時", "[自多気部十半随大当充身存]分", "[今次前毎初]回", "[今毎程態再]度",
    "[今来先毎]週", "[今昨毎]晩", "[今昨]夜", "[今毎翌]朝", "[時色別人日少段堂中年我早次度元前]々",
    "車掌|旦那|教授|刑事|巡査|警部|警察|探偵|担任|担当|顧問|監督|審判|後輩|同僚|上司|子供|大工|神父|両親|親切|苦労|馳走",
    "愁傷|世話|生憎|退屈|全部|一部|本当|結局|突然|絶対|偶然|当然|全然|早速|直接|普段|普通|一緒|一番|一応|一体|勿論|是非",
    "実際|全体|大体|折角|丁度|以前|以後|以来|最近|最初|最後|今後|本来|将来|現在|大変|余程|無論|正直|病院|学校|大学|高校|会社",
    "教室|電話|約束|近所|人魚|子猫|子犬|黒猫|金魚|地蔵|天狗|河童|妖怪|妖精|精霊|幽霊|悪魔|泥棒|人魚姫|白雪姫|歌姫",
    "師匠|女中|教頭|番頭|船頭|別嬪|観音|大勢|検事|判事|稲荷|天神|奉行|家老|待遠|先生|先輩|一生|人生|永遠|永久|未来|過去",
    "運命|世界|勝手|無理|素敵|綺麗|元気|随分|結構|案外|無事|本気|真剣|感謝|心配|邪魔|大事|大切|特別|別段|先刻|昔話|[時際事物所処]",
    "営業|企業|給仕|得意|宇宙|異国|女性|男性|理科|数学|英語|国語|体育|音楽|美術|保健|医学|万一|唯一|第一|模様|有様|同様|仕様|多様|異様", "[他会本御貴弊当各支商出]社",
)) + ")$")
# Tek kanjili soyadı ve adlar. Yalnızca önünde başka kanji yoksa sayılır.
_ONE_KANJI = set("森林原東南西北堀関辻岡谷泉星菅畑桂柳榊椿橘楠桜楓葵凛蓮翼翔薫忍誠剛健隆望恵愛舞遥渚雫茜碧蘭梓杏桃柊蛍静瞳"
                 "樹陸航仁渉徹淳潤豊勝聡亮匠奏律凪湊暁晶昴玲怜零礼鈴稔豪縁倫廉慧圭萌霞隼")
# Bu kanjilerden sonra gelen くん çoğunlukla fiil sonudur: 行くん, 聞くん
_VERB_KU = "行書聞動歩続着泣働抱引開叩磨焼履吹置解説導招退驚輝描築咲浮嘆省裂向届"
_ADDRESS = re.compile(r"(?:^|[、。！？!?…「\s])先輩(?=$|[、。！？!?…」\s])")


def is_honorific(source: str) -> bool:
    """Terim listesindeki bir girdi aslında saygı eki mi? (先輩, さん, -san)"""
    word = source.strip(" 〜~-")
    return word in SUFFIXES or fold(word) in _LATIN


def active_terms(terms: list[Term], keep_honorifics: bool) -> list[Term]:
    """Saygı ekleri olduğu gibi yazılacaksa onları sözlükten çıkarır. Kullanıcının elle seçtiği kalır."""
    return [t for t in terms if not keep_honorifics or t.status == MANUAL or not is_honorific(t.source)]


def _present(target: str, romaji: str) -> bool:
    """Ek çeviride geçiyor mu? Türkçe ekleri tanır: Nami-san'a, Nami-sanlar."""
    word = {"senpai": "se[nm]pai"}.get(romaji, re.sub(r"^(nii|nee)", r"\1-?", romaji))
    # senpai ve sensei tek başına da yazılır, diğerleri mutlaka bir ada bağlıdır
    before = r"(?<!\w)" if romaji in ("senpai", "sensei") else r"(?<=\w)[-‑–]"
    return bool(re.search(rf"{before}{word}(?:'\w+|{TURKISH_SUFFIX})(?!\w)", fold(target)))


class Honorifics:
    """names: AniList'ten (Latin, özgün) karakter adları. skip: elle başka karşılık verilen ekler."""

    def __init__(self, names: Iterable[tuple[str, str]] = (), skip: Iterable[str] = ()):
        self.skip = set(skip)
        parts = {p for _, native in names for p in re.findall(r"[一-鿿々]+|[ァ-ヴー]+|[ぁ-ん]+", native or "")}
        self.names = {p for p in parts if len(p) > 1}
        for p in parts:
            if re.match(r"[一-鿿]", p):  # 竈門炭治郎: ad ve soyadın sınırı yazılmaz, iki ucu da kabul et
                self.names |= {p[:n] for n in range(2, len(p))} | {p[n:] for n in range(1, len(p))}
                if len(p) == 1:
                    self.names.add(p)
        # AniList'te adı "母" (anne) veya "店長" (müdür) olan karakterler de var, bunlar kişi adı değil
        self.names = {n for n in self.names if not (_NOT_NAME_KANJI.fullmatch(n) or _NOT_NAME_KATAKANA.fullmatch(n))}

    def _known(self, before: str) -> str:
        """Ekten önceki metin bilinen bir karakter adıyla bitiyorsa o ad."""
        for n in range(min(12, len(before)), 0, -1):
            name = before[-n:]
            if name in self.names and (n > 1 or not re.search(r"[一-鿿々]$", before[:-1])):
                return name
        return ""

    def find(self, source: str) -> list[tuple[str, str]]:
        """Satırdaki saygı ekleri: [("ナミさん", "san")]. Aynı ek bir kez döner."""
        text = unicodedata.normalize("NFKC", source)
        found: dict[str, str] = {}
        for m in _ANY.finditer(text):
            suffix, before, after = m.group(), text[:m.start()], text[m.end():]
            if suffix in self.skip:
                continue
            other = suffix in _OTHER_WORD and re.match(_OTHER_WORD[suffix], after)
            name = self._known(before)
            if name and other and (suffix == "ちゃん" or len(name) == 1):
                continue  # "ルフィちゃんとしろ": ad + ちゃんと da olabilir
            other = other or (suffix in _OTHER_BEFORE and re.search(_OTHER_BEFORE[suffix] + "$", before))
            if not name and not other:
                katakana, kanji = _KATAKANA_END.search(before), _KANJI_END.search(before)
                if katakana and not _NOT_NAME_KATAKANA.search(before):
                    name = katakana.group()
                elif kanji and suffix != "たん" and not _NOT_NAME_KANJI.search(before):
                    if suffix != "くん" or before[-1] not in _VERB_KU:
                        name = kanji.group()
                elif before[-1:] in _ONE_KANJI and not re.search(r"[一-鿿々].$", before):
                    name = before[-1]
            if name:
                found.setdefault(SUFFIXES[suffix], name + suffix)
        if "先輩" not in self.skip and _ADDRESS.search(text):
            found.setdefault("senpai", "先輩")
        for name, word in re.findall(r"\b([A-Z][\w'’.]*)[-‑–]((?:nii|nee)?-?[a-z]+)\b", text):  # İngilizce altyazı
            romaji = word.replace("-", "").replace("sempai", "senpai")
            if romaji in _LATIN:
                found.setdefault(romaji, f"{name}-{word}")
        return [(text, romaji) for romaji, text in found.items()]

    def missing(self, source: str, target: str) -> list[tuple[str, str]]:
        """Özgün satırda olup çeviride olmayan ekler."""
        return [(text, romaji) for text, romaji in self.find(source) if not _present(target, romaji)]

    def rules(self) -> str:
        """Çeviri istemine eklenen kurallar."""
        table = ", ".join(f"{jp} → -{SUFFIXES[jp]}" for jp in ("さん", "ちゃん", "くん", "君", "様", "殿", "たん", "先輩",
                                                             "先生") if jp not in self.skip)
        alone = [text for jp, text in (("先輩", '先輩 için "senpai"'),
                                       ("先生", 'öğretmen veya usta anlamındaki 先生 için "sensei"')) if jp not in self.skip]
        address = f"\n- Tek başına hitap olan {', '.join(alone)} yaz." if alone else ""
        return f"""
- Japonca saygı eklerini koru, adın ardına kısa çizgiyle yaz: {table}.
  Örnek: ナミさん → Nami-san, ゾロ君 → Zoro-kun. Türkçe eki kesme işaretiyle ayır: Nami-san'a.
  Bu ekleri "Bey", "Hanım" veya "abi" diye çevirme, atlama, kaynakta olmayan yere de ekleme.
- Bir satırda "honorifics" varsa oradaki eklerin hepsi çeviride yer almalı.{address}
- たくさん, ちゃんと, 君 (sen) gibi saygı eki olmayan sözleri ve お母さん, お兄ちゃん, お客さん gibi akrabalık
  ve genel hitap sözlerini normal biçimde Türkçeye çevir."""


NO_HONORIFICS = "\n- Japonca saygı eklerini (-san, -kun, -sama) yazma, gerekiyorsa doğal bir Türkçe karşılık kullan."
REPAIR_RULES = """
Saygı eklerini (-san, -kun, -sama) silme. Eksik olanı adın ardına kısa çizgiyle ekle (Nami-san), Türkçe eki kesme
işaretiyle ayır (Nami-san'a)."""


def build(keep: bool, names: Iterable[tuple[str, str]], terms: list[Term]) -> Honorifics | None:
    """Ayar kapalıysa None döner. Elle seçilen karşılık (先輩 → abi) saygı eki kuralından önce gelir."""
    if not keep:
        return None
    return Honorifics(names, {t.source for t in terms if t.status == MANUAL and is_honorific(t.source)})
