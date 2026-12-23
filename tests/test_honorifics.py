"""Saygı ekleri: Japonca satırda bulma, çeviride arama ve LLM adımlarına yansıması."""
import json

import pytest
from test_core import FakeHTTP, chat

from yamasub import config, pipeline, quality, translate
from yamasub.honorifics import Honorifics, active_terms, build, is_honorific
from yamasub.llm import LLM
from yamasub.sources import Media
from yamasub.subs import Cue
from yamasub.terms import MANUAL, STRONG, Term

NAMES = [("Tanjirou Kamado", "竈門炭治郎"), ("Nanoha Takamachi", "高町なのは"), ("Rin Toosaka", "遠坂凛"),
         ("Monkey D. Luffy", "モンキー・D・ルフィ"), ("Mother", "母"), ("Manager", "店長")]


@pytest.mark.parametrize("text,expected", [
    ("ナミさん、待って！", {"san"}), ("ゾロ君とロビンちゃんは？", {"kun", "chan"}), ("田中さんまで来た", {"san"}),
    ("土方さん、新一君、井上くん", {"san", "kun"}), ("森さん、いますか", {"san"}), ("カカシ先生！", {"sensei"}),
    ("エミリアたんマジ天使", {"tan"}), ("エース兄さん", {"niisan"}), ("信長様のおなり", {"sama"}), ("村田先輩が来た", {"senpai"}),
    ("先輩、逃げて", {"senpai"}), ("えっ、先輩？", {"senpai"}), ("田中さんからの電話", {"san"}), ("奈々ちゃん", {"chan"}),
    # AniList adlarıyla: hiragana, tek kanji, ad ve soyadın ayrı kullanımı
    ("炭治郎さんだ", {"san"}), ("竈門くん", {"kun"}), ("なのはちゃん！", {"chan"}), ("凛ちゃん", {"chan"}),
    # İngilizce altyazıdan
    ("Nami-san, wait! Nii-san!", {"san"}), ("Kakashi-sensei", {"sensei"}),
])
def test_finds_real_honorifics(text, expected):
    assert {r for _, r in Honorifics(NAMES).find(text)} == expected


@pytest.mark.parametrize("text", [
    "たくさんあるよ", "ちゃんとしろ", "今日ちゃんと言う", "ルフィちゃんとしろ", "どこ行くんだ", "今日行くんです", "君は誰だ", "今日君が来た",
    "一生君を守る", "皆さん、お客さん", "お父さんとお母さん", "お兄ちゃん！", "義父さん", "赤ちゃん", "今日赤ちゃんが", "パン屋さん", "花屋さん",
    "看護師さん", "店長さん", "隊長さん", "王様と姫様", "神様", "お姫様", "同様に", "最近様子が変だ", "様々な", "去年同様", "宮殿へ",
    "諸君！", "コックさん", "昨日さんざん飲んだ", "今日さんぽ行こう", "学校の先輩です", "先生は医者だ", "さんじゅう", "貴様！",
    "well-known, T-shirt, re-chan",
])
def test_ignores_lookalikes(text):
    assert Honorifics(NAMES).find(text) == []


@pytest.mark.parametrize("target,ok", [
    ("Nami-san, bekle!", True), ("Bunu Nami-san'a ver.", True), ("Nami-sanlar geldi", True), ("NAMİ-SAN!", True),
    ("Nami, bekle!", False), ("Nami Hanım", False), ("Nami san", False), ("Sana söylüyorum Nami", False), ("Nami-sana", True),
])
def test_looks_for_suffix_in_translation(target, ok):
    assert (Honorifics().missing("ナミさん", target) == []) is ok


def test_senpai_counts_alone_or_attached():
    h = Honorifics()
    assert not h.missing("先輩！", "Senpai!") and not h.missing("田中先輩", "Tanaka-senpai'yi") and h.missing("先輩！", "Abi!")


def test_manual_choice_wins():
    terms = [Term("先輩", ["abi"], chosen="abi", status=MANUAL), Term("先生", ["hoca"], chosen="hoca", status=STRONG),
             Term("仲間", ["nakama"], chosen="nakama", status=STRONG)]
    assert [t.source for t in active_terms(terms, True)] == ["先輩", "仲間"] and active_terms(terms, False) == terms
    h = build(True, (), terms)
    assert h.find("先輩、田中先輩") == [] and "先輩" not in h.rules() and "先生" in h.rules()
    assert build(False, (), terms) is None
    assert is_honorific("〜さん") and is_honorific("-san") and is_honorific("Senpai") and not is_honorific("隊長")


CUES = [Cue(0, 3000, "ナミさん、待って"), Cue(3000, 6000, "たくさんある")]


def test_translation_asks_for_honorifics_and_repairs_missing_ones():
    seen = []

    def handler(url, kw):
        system, req = kw["json"]["messages"][0]["content"], json.loads(kw["json"]["messages"][1]["content"])
        seen.append((system, req))
        if "problems" in req["lines"][0]:
            return chat({"lines": [{"id": 0, "text": "Nami-san, bekle"}]})
        return chat({"lines": [{"id": 0, "text": "Nami, bekle"}, {"id": 1, "text": "Çok var"}]})
    out = translate.translate(LLM("u", "m", "k", FakeHTTP(handler)), CUES, [], Media(1, ["T"], [("Nami", "ナミ")]), "T",
                              lambda *_: None, honorifics=Honorifics())
    assert out == {0: "Nami-san, bekle", 1: "Çok var"}
    (system, first), (fix_system, fix) = seen
    assert "-san" in system and "[[" not in system + fix_system
    assert [line.get("honorifics") for line in first["lines"]] == [["-san"], None]
    assert fix["lines"][0]["problems"] == ["'ナミさん' için '-san' eki yazılmamış"] and fix["names"]


def test_shortening_cannot_drop_the_honorific():
    """Hız sorunu giderilirken ek silinirse sorun sayısı azalmaz ve yeni metin reddedilir."""
    cue = [Cue(0, 1000, "ナミさん、待って")]
    llm = LLM("u", "m", "k", FakeHTTP(lambda *_: chat({"lines": [{"id": 0, "text": "Nami, bekle!"}]})))
    texts = {0: "Nami-san, lütfen beni orada bekle!"}
    assert translate.repair(llm, cue, texts, [], lambda *_: None, lambda: False, honorifics=Honorifics()) == {}


def test_off_means_no_check_and_a_clear_instruction():
    assert quality.check([Cue(0, 3000, "ナミさん", "Nami")], []) == []
    http = FakeHTTP(lambda *_: chat({"lines": [{"id": 0, "text": "Nami"}, {"id": 1, "text": "Çok"}]}))
    translate.translate(LLM("u", "m", "k", http), CUES, [], None, "T", lambda *_: None)
    assert len(http.calls) == 1 and "yazma" in http.calls[0][2]["json"]["messages"][0]["content"]


def test_research_skips_honorific_terms():
    cues = [Cue(0, 1000, "先輩、仲間だ")]
    http = FakeHTTP(lambda *_: chat({"terms": [{"source": "先輩", "variants": ["abi"]},
                                               {"source": "仲間", "variants": ["nakama"]}]}))
    for keep, expected in ((True, ["仲間"]), (False, ["先輩", "仲間"])):
        s = config.Settings(use_anilist=False, use_forums=False, honorifics=keep)
        ev = pipeline.research(cues, "", None, [], [], s, LLM("u", "m", "k", http), "", lambda *_: None, lambda: False)
        assert [t.source for t in ev.terms] == expected
        assert ("hitaplar" in http.calls[-1][2]["json"]["messages"][0]["content"]) is not keep
