"""Asıl model kopunca yedek modele geçiş."""
import pytest
import requests

from altyazi import evaluate
from altyazi.llm import LLM, LLMError
from test_core import CUES, NAKAMA, FakeHTTP, Reply, chat, translator


def server(status):
    """status: model -> HTTP kodu ya da fırlatılacak hata. Listede olmayan model çalışır."""
    def handler(url, kw):
        answer = status.get(kw["json"]["model"], 200)
        if isinstance(answer, Exception):
            raise answer
        return chat({"model": kw["json"]["model"]}) if answer == 200 else Reply(answer)
    return FakeHTTP(handler)


def make(status, spares=("b", "c")):
    http, waits, notes = server(status), [], []
    llm = LLM("http://x", "a", "k", http, waits.append, spares)
    llm.on_wait = notes.append
    return llm, http, waits, notes


def models(http):
    return [kw["json"]["model"] for _, _, kw in http.calls]


@pytest.mark.parametrize("code", [503, 504, 429])
def test_switches_after_two_failures_and_stays(code):
    llm, http, waits, notes = make({"a": code})
    assert llm.json("s", "u") == {"model": "b"}
    assert models(http) == ["a", "a", "b"] and sum(waits) == 4 and "b deneniyor" in notes[-1]
    llm.json("s", "u")
    assert models(http)[-1] == "b"  # aynı bölümde asıl modele dönüp yeniden vakit kaybetmez
    llm.restart()
    assert llm.model == "a" and llm.spares == ["b", "c"]


def test_timeout_switches_at_once():
    llm, http, _, _ = make({"a": requests.ReadTimeout()})
    assert llm.json("s", "u") == {"model": "b"} and models(http) == ["a", "b"]


def test_no_internet_is_not_the_models_fault():
    llm, http, _, _ = make(dict.fromkeys("abc", requests.ConnectionError()))
    with pytest.raises(LLMError, match="bağlantı kurulamadı"):
        llm.json("s", "u")
    assert set(models(http)) == {"a"}


def test_unknown_spare_is_skipped():
    llm, http, _, _ = make({"a": 503, "b": 404})
    assert llm.json("s", "u") == {"model": "c"} and llm.fallbacks == ["c"]
    llm, http, waits, _ = make({"a": 503, "b": 404, "c": 404})
    with pytest.raises(LLMError, match="503") as error:
        llm.json("s", "u")
    assert models(http)[-5:] == ["a"] * 5 and "Hiçbir model" not in str(error.value)


def test_all_busy_names_every_model():
    llm, http, waits, _ = make(dict.fromkeys("abc", 503))
    with pytest.raises(LLMError, match="• a: sunucu hatası 503\n• b: sunucu hatası 503\n• c"):
        llm.json("s", "u")
    assert models(http) == ["a"] * 2 + ["b"] * 2 + ["c"] * 5


def test_wrong_main_model_or_key_is_reported_not_hidden():
    for code, text in ((404, "'a' modeli bulunamadı"), (401, "API key")):
        with pytest.raises(LLMError, match=text):
            make({"a": code})[0].json("s", "u")


def test_comparison_never_mixes_models():
    """Rapordaki iki çeviri aynı modelle yapılmalı: ilk yanıttan sonra model değişmez."""
    calls = []

    def handler(url, kw):
        calls.append(kw["json"]["model"])
        return translator(url, kw) if len(calls) <= 3 else Reply(503)
    llm = LLM("u", "a", "k", FakeHTTP(handler), lambda s: None, ["b"])
    with pytest.raises(LLMError):
        evaluate.compare(llm, CUES, NAKAMA, None, "t", lambda *_: None, lambda: False)
    assert set(calls) == {"a"}
