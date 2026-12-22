"""OpenAI uyumlu sohbet API'si (Gemini, OpenAI veya yereldeki Ollama ile çalışır)."""

from __future__ import annotations

import json
import re
import time
from typing import Callable

import requests

from .subs import Cancelled


WAITS = (4.0, 16.0, 60.0, 60.0)  # başarısız denemeler arasındaki bekleme, saniye


class LLMError(Exception):
    pass


class _Trouble(Exception):
    """Geçici sorun. switch_after: bu kadar başarısız denemeden sonra yedek modele geçilir, None ise geçilmez."""

    def __init__(self, reason: str, switch_after: int | None = 2, wait: float = 0.0, missing: bool = False):
        super().__init__(reason)
        self.reason, self.switch_after, self.wait, self.missing = reason, switch_after, wait, missing


class LLM:
    """fallbacks: asıl model yoğunsa, kotası dolduysa veya yanıt vermiyorsa sırayla denenecek modeller."""

    def __init__(self, url: str, model: str, key: str, http=requests, sleep=time.sleep, fallbacks=()):
        self.url, self.key = url.rstrip("/"), key
        self.main = self.model = model
        self.fallbacks = [m for m in dict.fromkeys(fallbacks) if m and m != model]
        self.spares = list(self.fallbacks)
        self.http, self.sleep = http, sleep
        self.tokens = 0  # bu nesneyle harcanan toplam token
        self.one_model = False  # True ise ilk yanıttan sonra model değişmez
        self.answered = False
        self.json_mode = True
        self.cancelled: Callable[[], bool] = lambda: False
        self.on_wait: Callable[[str], None] = lambda text: None

    def restart(self) -> None:
        """Yeni bir bölüme yeniden asıl modelle başlar."""
        self.model, self.spares = self.main, list(self.fallbacks)

    def _next_model(self, reason: str) -> bool:
        if not self.spares or (self.one_model and self.answered):
            return False
        old, self.model = self.model, self.spares.pop(0)
        self.on_wait(f"{old}: {reason}. {self.model} deneniyor…")
        return True

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def _pause(self, seconds: float, reason: str) -> None:
        """Beklerken durdurma isteğini de dinler."""
        self.on_wait(f"LLM: {reason}, {seconds:.0f} sn sonra yeniden denenecek…")
        while seconds > 0:
            if self.cancelled():
                raise Cancelled()
            self.sleep(min(1, seconds))
            seconds -= 1

    def models(self) -> list[str]:
        """Bu anahtarla kullanılabilen modeller. Anahtarı denemek için de kullanılır."""
        try:
            r = self.http.get(f"{self.url}/models", headers=self._headers(), timeout=30)
        except requests.RequestException as exc:
            raise LLMError(f"Bağlantı kurulamadı ({type(exc).__name__}).") from None
        if r.status_code != 200:
            raise LLMError(f"Anahtar kabul edilmedi (HTTP {r.status_code}).")
        return sorted(str(m.get("id", "")).removeprefix("models/") for m in r.json().get("data", []))

    def _request(self, messages: list[dict]) -> dict:
        body = {"model": self.model, "messages": messages}
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            r = self.http.post(f"{self.url}/chat/completions", json=body, headers=self._headers(), timeout=180)
        except requests.ReadTimeout:
            raise _Trouble("zamanında yanıt vermedi", switch_after=1) from None  # zaten 3 dakika beklendi
        except requests.RequestException as exc:
            raise _Trouble(f"bağlantı kurulamadı ({type(exc).__name__})", switch_after=None) from None
        code = r.status_code
        if code == 429 or code >= 500:
            try:
                wait = min(120.0, float(r.headers.get("Retry-After", 0)))
            except (TypeError, ValueError):
                wait = 0.0
            raise _Trouble("kota veya istek sınırı doldu" if code == 429 else f"sunucu hatası {code}", wait=wait)
        if code == 400 and self.json_mode:
            self.json_mode = False  # servis bu ayarı desteklemiyor olabilir, istem zaten JSON istiyor
            return self._request(messages)
        if code in (400, 404) and self.model != self.main:
            raise _Trouble("bu serviste kullanılamıyor", missing=True)
        if code in (400, 401, 403):
            raise LLMError(f"LLM isteği reddedildi (HTTP {code}). API key ve model adını kontrol et.")
        if code == 404:
            raise LLMError(f"'{self.model}' modeli bulunamadı. Ayarlardan model adını değiştir.")
        if code != 200:
            raise LLMError(f"LLM hatası: HTTP {code}")
        try:
            data = r.json()
            self.tokens += int((data.get("usage") or {}).get("total_tokens") or 0)
            return parse_json(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise _Trouble("yanıt geçerli JSON değildi") from None

    def json(self, system: str, user: str) -> dict:
        """Yanıtı JSON olarak döner. Sorun geçiciyse bekleyip yeniden dener, sürerse yedek modele geçer."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        tried, failures = [], 0
        while True:
            if self.cancelled():
                raise Cancelled()
            if self.model not in tried:
                tried.append(self.model)
            try:
                answer = self._request(messages)
                self.answered = True
                return answer
            except _Trouble as trouble:
                failures += 1
                if trouble.missing:
                    tried.remove(self.model)
                    self.fallbacks.remove(self.model)
                    if not self._next_model(trouble.reason):
                        self.model = self.main  # başka yedek yok, asıl modeli beklemeye dön
                    failures = 0
                    continue
                if trouble.switch_after and failures >= trouble.switch_after and self._next_model(trouble.reason):
                    failures = 0
                    continue
                if failures > len(WAITS):
                    names = f" Denenen modeller: {', '.join(tried)}." if len(tried) > 1 else ""
                    raise LLMError(f"LLM yanıt vermedi: {trouble.reason}.{names}") from None
                self._pause(max(WAITS[failures - 1], trouble.wait), trouble.reason)


def parse_json(text: str) -> dict:
    text = re.sub(r"^\s*```(?:json)?|```\s*$", "", text.strip())
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("JSON nesnesi bekleniyordu")
    return value
