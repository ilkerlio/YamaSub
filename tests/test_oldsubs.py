"""Eski Türkçe çeviriler: okuma, AniSub API'si ve terim kararındaki ağırlığı."""
import io
import json
import shutil
import subprocess
import zipfile

import pytest
from test_core import FakeHTTP, Reply, chat

from altyazi import config, oldsubs, pipeline
from altyazi.llm import LLM
from altyazi.oldsubs import Library, OldSub
from altyazi.sources import Media, Post, SourceError
from altyazi.subs import Cue
from altyazi.terms import MIXED, STRONG, OldText, Term, decide

SRT = "1\n00:00:01,000 --> 00:00:02,000\n{}\n"
ASS = """[Script Info]
ScriptType: v4.00+
[V4+ Styles]
Format: Name, Fontname, Fontsize
Style: Default,Arial,20
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\i1}Korsanlar Kralı\\Nolacağım!
Dialogue: 0,0:00:02.00,0:00:03.00,OP-Romaji,,0,0,0,,Şarkı sözü
Dialogue: 0,0:00:02.00,0:00:03.00,Tabela,,0,0,0,,Balıkçı
Dialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,Çeviri: Birisi
Comment: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,not
"""


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


def test_only_dialogue_is_read():
    sub = oldsubs.read(ASS.encode("utf-8"), "a.ass", "X Fansub")
    assert sub.lines == ["Korsanlar Kralı olacağım!"] and sub.translator == "X Fansub"


def test_old_turkish_encoding():
    assert oldsubs.read(SRT.format("Şeytan meyvesi ığüöç").encode("cp1254"), "a.srt").lines == ["Şeytan meyvesi ığüöç"]


def test_archives(tmp_path):
    data = zipped({"Paket/01.srt": SRT.format("bir"), "Paket/02.ASS": ASS, "oku.txt": "x", "__MACOSX/01.srt": "x"})
    assert oldsubs.read(data, "p.zip").lines == ["bir", "Korsanlar Kralı olacağım!"]
    if oldsubs._bsdtar():
        (tmp_path / "[Grup] 01.srt").write_text(SRT.format("yedi zip"), encoding="utf-8")
        subprocess.run([oldsubs._bsdtar(), "--format=7zip", "-cf", tmp_path / "p.7z", "-C", tmp_path, "[Grup] 01.srt"],
                       check=True)
        assert oldsubs.read((tmp_path / "p.7z").read_bytes(), "p.7z").lines == ["yedi zip"]
    with pytest.raises(ValueError, match="okunabilir altyazı yok"):
        oldsubs.read(zipped({"a.txt": "x"}), "p.zip")
    with pytest.raises(ValueError, match="açılamadı"):
        oldsubs.read(b"PK\x03\x04bozuk", "p.zip")


def test_big_pack_is_sampled_evenly():
    names = [f"{n:04d}.srt" for n in range(1130)]
    picked = oldsubs._spread(names)
    assert 50 <= len(picked) <= 60 and picked[0] == "0000.srt" and picked[-1] > "1100.srt"


# --- karar ---

def old(**groups):
    return OldText([OldSub(who, who, lines) for who, lines in groups.items()])


def term(*variants, common=()):
    return Term("仲間", list(variants), variants[0], common=list(common))


def test_translators_agree_with_no_forum_data():
    t = term("yoldaş", "nakama")
    decide(t, [], 5, old(a=["Nakamalarım!", "O benim nakamam.", "Nakama"], b=["nakama nedir", "Nakamayız", "yoldaş"]))
    assert (t.chosen, t.status, t.old) == ("nakama", STRONG, {"yoldaş": 1, "nakama": 5})


def test_every_translator_has_one_vote():
    """200 satırlık tek ekip, üç küçük ekibin ortak tercihini ezmemeli."""
    t = term("yoldaş", "nakama")
    decide(t, [], 5, old(buyuk=[f"yoldaş {i}" for i in range(200)], b=["nakama 1", "nakama 2"], c=["nakama 3", "nakama 4"],
                         d=["nakama 5", "nakama 6"]))
    assert t.chosen == "nakama" and t.old["yoldaş"] == 200


def test_disagreement_between_viewers_and_translators_is_marked():
    t = term("yoldaş", "nakama")
    decide(t, [Post(f"nakama {i}", "tr", "forum") for i in range(12)], 5, old(a=[f"yoldaş {i}" for i in range(12)]))
    assert t.status == MIXED and t.chosen == "yoldaş"  # eşitlikte LLM önerisi


def test_everyday_word_counts_half_and_is_never_strong():
    t = term("arkadaş", "nakama", common=["arkadaş"])
    decide(t, [], 5, old(a=[f"arkadaş {i}" for i in range(12)] + [f"nakama {i}" for i in range(8)]))
    assert t.chosen == "nakama" and t.old == {"arkadaş": 12, "nakama": 8}
    t = term("Baba", "ihtiyar", common=["Baba"])
    decide(t, [], 5, old(a=[f"Baba {i}" for i in range(20)] + ["ihtiyar"]))
    assert (t.chosen, t.status) == ("Baba", MIXED)


def test_copied_file_and_line_breaks_do_not_add_votes():
    text = old(a=["ruh", "gücü"] + ["ruh gücü var"] * 5)
    assert text.count(["ruh gücü", "ruh"]) == [{"ruh gücü": 1, "ruh": 1}]


def test_saved_decision_is_reviewed_once_when_old_translations_appear():
    t = term("yoldaş", "nakama")
    t.chosen, t.status, t.saved = "yoldaş", STRONG, True
    evidence = old(a=[f"nakama {i}" for i in range(9)])
    decide(t, [], 5, evidence)
    assert t.chosen == "nakama" and not t.saved
    t.saved, t.chosen = True, "yoldaş"  # kullanıcı sonradan başka karar kaydetmiş olsun
    decide(t, [], 5, evidence)
    assert t.chosen == "yoldaş"


def test_phrases_show_established_names():
    lines = ["Ben Korsanlar Kralı olacağım!", "Sen mi Korsanlar Kralı'nı arıyorsun?", "Yarın Şeytan Meyvesi yiyecek.",
             "O bir Şeytan Meyvesi!", "Bu Şeytan Meyvesi'nin gücü.", "Hey, Zoro nerede?", "Bak, Zoro geldi.",
             "Gel Zoro!", "Hadi gidelim.", "Hadi bakalım.", "Hadi!", "Yine Korsanlar Kralı dedi."]
    found = oldsubs.phrases([OldSub("a", "a", lines)], ["Roronoa Zoro"])
    assert found == ["Korsanlar Kralı (3)", "Şeytan Meyvesi (3)"]


# --- AniSub ---

def item(n, who="A", kind="Paket", downloads=0, **kw):
    return {"subtitle_id": n, "subtitle_language": "Türkçe", "subtitle_translator": who, "content_type": kind,
            "is_ai_translated": False, "downloads_count": downloads,
            "media_info": {"media_anilist_id": 21, "title_romaji": "ONE PIECE"}, **kw}


class AniSub(FakeHTTP):
    """Yanıt biçimleri 22 Aralık 2026'da canlı API'den ve belgesinden alındı."""

    def __init__(self, items, status=200, nested=True):
        super().__init__(self.serve)
        self.items, self.status, self.nested = items, status, nested

    def serve(self, url, kw):
        if "cdn" in url:
            assert "headers" not in kw  # token başka sunucuya gitmemeli
            reply = Reply()
            reply.content = zipped({"1.srt": SRT.format("Nakamalarım!"), "2.srt": SRT.format("O bir nakama."),
                                    "3.srt": SRT.format("Nakamasın.")})
            return reply
        assert kw["headers"]["Authorization"] == "Bearer t"
        if self.status != 200:
            return Reply(self.status)
        if url.endswith("/me"):
            return Reply(body={"success": True, "data": {"user_name": "deneme"}})
        if url.endswith("/download"):
            assert "/integrations/" in url  # uygulamalar için olan adres
            return Reply(body={"success": True, "data": {"download_url": "https://cdn.anisub.co/x.zip",
                                                         "filename": "x.zip", "file_size": 900}})
        page = kw["params"]["page"]
        listing = {"data": self.items[(page - 1) * 2:page * 2], "meta": {"last_page": -(-len(self.items) // 2)}}
        return Reply(body={"success": True, "data": listing} if self.nested else {"success": True, **listing})


ONE_PIECE = Media(21, ["ONE PIECE"], [])


@pytest.mark.parametrize("nested", [True, False])
def test_search_takes_only_human_turkish_translations_of_this_series(nested):
    items = [item(1), item(2, is_ai_translated=True), item(3, subtitle_language="İngilizce"),
             item(4, media_info={"media_anilist_id": 99, "title_romaji": "ONE PIECE"}), item(5, "B")]
    assert [i["subtitle_id"] for i in oldsubs.search(["One Piece"], ONE_PIECE, "t", AniSub(items, nested=nested))] == [1, 5]


def test_real_answer_is_understood():
    """Canlı API'den kısaltılmış gerçek kayıtlar: çevirmen alanı boş olabiliyor, ham altyazılar da listede."""
    info = {"media_anilist_id": 21, "title_romaji": "ONE PIECE", "title_english": "ONE PIECE"}
    items = [{"subtitle_id": 3447, "subtitle_language": "İngilizce", "subtitle_translator": "Bolletje", "subtitle_type": "Ham",
              "content_type": "Bölüm: 1", "is_ai_translated": False, "downloads_count": 832, "media_info": info},
             {"subtitle_id": 1314, "subtitle_language": "Türkçe", "subtitle_translator": None, "content_type": "Paket",
              "is_ai_translated": False, "downloads_count": 198, "uploader": {"display_name": "1see0ne"}, "media_info": info},
             {"subtitle_id": 2331, "subtitle_language": "Türkçe", "subtitle_translator": "Magnum357",
              "content_type": "Paket", "is_ai_translated": False, "downloads_count": 204, "media_info": info}]
    found = oldsubs.search(["One Piece"], ONE_PIECE, "t", AniSub(items))
    assert [oldsubs._translator(i) for i in oldsubs.choose(found)] == ["Magnum357", "1see0ne"]


def test_choice_prefers_packs_and_different_translators():
    items = [item(1, "A", "Bölüm: 1", 999), item(2, "A", "Paket", 5), item(3, "B", "Bölüm: 7", 50), item(4, "C", "Paket", 9),
             item(5, "A", "Paket", 500)]
    assert [i["subtitle_id"] for i in oldsubs.choose(items, 4)] == [5, 4, 3, 2]


def collect(library, http, token="t"):
    return oldsubs.collect(library, ["anilist:21", "one piece"], ["One Piece"], ONE_PIECE, token, lambda *_: None,
                           lambda: False, http)


def test_collect_downloads_once_and_keeps_user_files(tmp_path):
    library, http = Library(tmp_path / "arsiv"), AniSub([item(1, "Aqua Fansub")])
    (tmp_path / "eski.srt").write_text(SRT.format("yoldaşım"), encoding="utf-8")
    library.add_files("one piece", [str(tmp_path / "eski.srt")])  # AniList kaydı bulunmadan eklendi
    subs, warnings = collect(library, http)
    assert [s.translator for s in subs] == ["eski.srt", "Aqua Fansub"] and not warnings and len(http.calls) == 3
    again, _ = collect(library, http)
    assert sorted(s.name for s in again) == ["eski.srt", "x.zip"] and len(http.calls) == 3  # yeniden indirilmedi
    assert collect(library, None, token="")[0]  # token silinse de eldekiler kullanılır


def test_problems_do_not_stop_the_research(tmp_path):
    subs, warnings = collect(Library(tmp_path), AniSub([], 401))
    assert subs == [] and warnings == ["AniSub: token geçersiz"]
    with pytest.raises(SourceError, match="günlük istek sınırı"):
        oldsubs.check_token("t", AniSub([], 429))
    assert oldsubs.check_token("t", AniSub([])) == "deneme"


def test_research_uses_old_translations(tmp_path):
    asked = []

    def llm(url, kw):
        asked.append(json.loads(kw["json"]["messages"][1]["content"]))
        return chat({"terms": [{"source": "仲間", "variants": ["yoldaş", "nakama"], "suggested": "yoldaş"}]})
    library = Library(tmp_path)
    library.save("one piece", [OldSub("a", "Aqua Fansub", ["Bu benim Nakama Gemim.", "Şu Nakama Gemim nerede?",
                                                           "Ah Nakama Gemim!", "nakamayız", "nakamalar"], True)], 0)
    s = config.Settings(use_x=False, use_forums=False, use_anilist=False, min_mentions=4)
    ev = pipeline.research([Cue(0, 1000, "仲間だ")], "One Piece", None, [], [], s, LLM("u", "m", "k", FakeHTTP(llm)), "",
                           lambda *_: None, lambda: False, library=library)
    assert asked[0]["old_translations"] == ["Nakama Gemim (3)"] and ev.old == {"Aqua Fansub": 5}
    assert (ev.terms[0].chosen, ev.terms[0].status) == ("nakama", STRONG)


@pytest.mark.skipif(not shutil.which("bsdtar") and not shutil.which("tar"), reason="tar yok")
def test_tool_detection_never_accepts_gnu_tar():
    tool = oldsubs._bsdtar()
    assert tool is None or "bsdtar" in subprocess.run([tool, "--version"], capture_output=True, text=True).stdout
