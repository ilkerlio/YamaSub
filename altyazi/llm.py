"""OpenAI uyumlu sohbet API'si (Gemini, OpenAI veya yereldeki Ollama ile çalışır)."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

import requests

from .subs import Cancelled

WAITS = (4.0, 16.0, 60.0, 60.0)  # başarısız denemeler arasındaki bekleme, saniye
TIMEOUT = (20, 240)  # bağlanma ve yanıt süresi, uzun bir parça bir dakikayı aşabilir


class LLMError(Exception):
    pass


class QuotaError(LLMError):
    """Bütün modellerin hakkı bitti, beklemeden yeniden denemenin anlamı yok."""


class BadAnswer(LLMError):
    """Yanıt JSON değil. Çoğunlukla uzun yanıt yarıda kesildiği için olur, daha az satırla yeniden istenebilir."""


class _Trouble(Exception):
    """Geçici sorun.

    switch_after: bu kadar başarısız denemeden sonra yedek modele geçilir, None ise geçilmez.
    hopeless: beklemenin faydası yok, örneğin günlük hak bitti.
    """

    def __init__(self, reason: str, switch_after: int | None = 2, wait: float = 0.0, missing: bool = False,
                 hopeless: bool = False):
        super().__init__(reason)
        self.reason, self.switch_after, self.wait = reason, switch_after, wait
        self.missing, self.hopeless = missing, hopeless


def _retry_after(r) -> float:
    try:
        return float(r.headers.get("Retry-After", 0))
    except (TypeError, ValueError):
        return 0.0


def _quota_trouble(r) -> _Trouble:
    """429 yanıtını yorumlar: günlük hak mı bitti, dakikalık sınır mı doldu?

    Google günlük hak bitince de "29 sn sonra dene" diyebilir, bu yüzden önce quotaId'ye bakılır.
    """
    try:
        body = r.json()
    except ValueError:
        body = {}
    if isinstance(body, list):  # Gemini'nin OpenAI uyumlu adresi hatayı tek elemanlı listeye sarar
        body = body[0] if body else {}
    error = body.get("error") if isinstance(body, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    violations = [v for d in details or [] if isinstance(d, dict)
                  for v in d.get("violations") or [] if isinstance(v, dict)]
    text = json.dumps(body)
    m = re.search(r"retry in (?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)s)?", text)
    wait = int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + float(m[3] or 0) if m else 0.0
    wait = wait or _retry_after(r)

    daily = [v for v in violations if "PerDay" in str(v.get("quotaId"))]
    limits = {str(v["quotaValue"]) for v in daily or violations if v.get("quotaValue")}
    limits = limits or set(re.findall(r"limit: (\d+)", text))
    count = f" ({limits.pop()} istek)" if len(limits) == 1 and "_requests" in text else ""
    if count == " (0 istek)":
        return _Trouble("bu hesabın ücretsiz katmanında kapalı", switch_after=1, hopeless=True)
    if "insufficient_quota" in text:
        return _Trouble("hesabın kredisi bitmiş", switch_after=1, hopeless=True)
    if daily or "per day" in text or wait > 900:
        return _Trouble(f"günlük istek hakkı doldu{count}", switch_after=1, hopeless=True)
    if violations or wait:
        return _Trouble("dakikalık sınır doldu", switch_after=3, wait=min(wait + 1, 90.0))
    return _Trouble("kota veya istek sınırı doldu")


def next_reset(now: datetime | None = None) -> str:
    """Google günlük hakları Pasifik saatiyle gece yarısı yeniler. Yerel saatle döner: "yarın 11:00"."""
    now = now or datetime.now().astimezone()
    try:
        pacific = ZoneInfo("America/Los_Angeles")
    except Exception:  # Windows'ta saat dilimi verisi bulunmayabilir
        pacific = timezone(timedelta(hours=-8))
    midnight = (now.astimezone(pacific) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    local = midnight.astimezone(now.tzinfo)
    return f"{'bugün' if local.date() == now.date() else 'yarın'} {local:%H:%M}"


class LLM:
    """fallbacks: asıl model yoğunsa, kotası dolduysa veya yanıt vermiyorsa sırayla denenecek modeller.

    batch: bir istekte gönderilecek altyazı satırı. Ücretsiz katmanda günlük istek sayısı çok az, token bol
    olduğu için büyük tutulur. Küçük yerel modellerde düşürülmeli.
    """

    def __init__(self, url: str, model: str, key: str, http=requests, sleep=time.sleep, fallbacks=(),
                 batch: int = 120):
        self.url, self.key = url.rstrip("/"), key
        self.main = self.model = model
        self.fallbacks = [m for m in dict.fromkeys(fallbacks) if m and m != model]
        self.spares = list(self.fallbacks)
        self.http, self.sleep = http, sleep
        self.batch = batch
        self.requests = 0  # yanıtlanan istek sayısı
        self.tokens = 0  # bu nesneyle harcanan toplam token
        self.reasons: dict[str, str] = {}  # yanıt vermeyen model -> neden
        self.warning = ""  # iş bitti ama bir adım eksik kaldıysa kullanıcıya gösterilecek not
        self.one_model = False  # True ise ilk yanıttan sonra model değişmez
        self.answered = False
        self.json_mode = True
        self.cancelled: Callable[[], bool] = lambda: False
        self.on_wait: Callable[[str], None] = lambda text: None

    def restart(self) -> None:
        """Yeni bir bölüme yeniden asıl modelle başlar."""
        self.model, self.spares, self.reasons, self.warning = self.main, list(self.fallbacks), {}, ""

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

    def _explain(self, trouble: _Trouble) -> str:
        """Kullanıcının ne yapacağını bilmesi için: hangi model neden yanıt vermedi, hak ne zaman yenilenir?"""
        many = len(self.reasons) > 1
        text = "Hiçbir model yanıt vermedi." if many else f"LLM yanıt vermedi: {trouble.reason}."
        if any("günlük" in why for why in self.reasons.values()) and "googleapis" in self.url:
            text += f" Günlük hakların yenilenme saati: {next_reset()}."
        return text + "".join(f"\n• {m}: {why}" for m, why in self.reasons.items() if many)

    def _request(self, messages: list[dict]) -> dict:
        body = {"model": self.model, "messages": messages}
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            r = self.http.post(f"{self.url}/chat/completions", json=body, headers=self._headers(), timeout=TIMEOUT)
        except requests.ReadTimeout:
            raise _Trouble("zamanında yanıt vermedi", switch_after=1) from None  # zaten dakikalarca beklendi
        except requests.RequestException as exc:
            raise _Trouble(f"bağlantı kurulamadı ({type(exc).__name__})", switch_after=None) from None
        code = r.status_code
        if code == 429:
            raise _quota_trouble(r)
        if code >= 500:
            raise _Trouble(f"sunucu hatası {code}", wait=min(120.0, _retry_after(r)))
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
        self.requests += 1
        try:
            data = r.json()
            self.tokens += int((data.get("usage") or {}).get("total_tokens") or 0)
            return parse_json(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise BadAnswer("LLM yanıt vermedi: yanıt geçerli JSON değildi.") from None

    def json(self, system: str, user: str, tries: int = 1) -> dict:
        """Yanıtı JSON olarak döner. Sorun geçiciyse bekleyip yeniden dener, sürerse yedek modele geçer.

        Yanıt JSON değilse tries kadar yeniden ister, sonra BadAnswer verir. İsteği küçültmek çağırana kalır.
        """
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        failures = 0
        while True:
            if self.cancelled():
                raise Cancelled()
            try:
                answer = self._request(messages)
                self.answered = True
                self.reasons.pop(self.model, None)
                return answer
            except BadAnswer:
                tries -= 1
                if tries < 1:
                    raise
            except _Trouble as trouble:
                failures += 1
                if trouble.missing:
                    self.fallbacks.remove(self.model)
                    if not self._next_model(trouble.reason):
                        self.model = self.main  # başka yedek yok, asıl modeli beklemeye dön
                    failures = 0
                    continue
                self.reasons[self.model] = trouble.reason
                if trouble.switch_after and failures >= trouble.switch_after and self._next_model(trouble.reason):
                    failures = 0
                    continue
                if trouble.hopeless or failures > len(WAITS):
                    raise (QuotaError if trouble.hopeless else LLMError)(self._explain(trouble)) from None
                self._pause(max(WAITS[failures - 1], trouble.wait), trouble.reason)


def parse_json(text: str) -> dict:
    text = re.sub(r"^\s*```(?:json)?|```\s*$", "", text.strip())
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("JSON nesnesi bekleniyordu")
    return value
