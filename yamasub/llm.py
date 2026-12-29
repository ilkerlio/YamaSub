"""OpenAI uyumlu sohbet API'si (Gemini, OpenAI veya yereldeki Ollama ile çalışır)."""

from __future__ import annotations

import json
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from .subs import Cancelled

COOL = (8.0, 30.0, 60.0, 120.0, 240.0)  # art arda hata veren modelin dinlendirileceği süre, saniye
HOLD = 40.0  # iyi bir model bu süre içinde yeniden denenebilecekse zayıf modele geçilmez
PATIENCE = 15 * 60.0  # hiçbir model yanıt vermezken en fazla bu kadar beklenir
TIMEOUT = (20, 240)  # bağlanma ve yanıt süresi, uzun bir parça bir dakikayı aşabilir
_WEAK = re.compile(r"lite|gemma|nano|(?<!ge)mini|:free", re.I)  # çevirisi bir miktar daha zayıf, hakkı bol modeller


class LLMError(Exception):
    pass


class QuotaError(LLMError):
    """Bütün modellerin hakkı bitti, beklemeden yeniden denemenin anlamı yok."""


class BadAnswer(LLMError):
    """Yanıt JSON değil. Çoğunlukla uzun yanıt yarıda kesildiği için olur, daha az satırla yeniden istenebilir."""


class Refused(BadAnswer):
    """Model boş yanıt verdi. Çoğunlukla parçadaki tek bir satırı içerik kuralı yüzünden reddettiği için olur."""


class _Trouble(Exception):
    """Bu modelden yanıt alınamadı.

    wait: sunucunun istediği bekleme. dead: beklemenin faydası yok, örneğin günlük hak bitti.
    gone: model bu serviste hiç yok. network: sorun modelde değil bağlantıda.
    """

    def __init__(self, reason: str, wait: float = 0.0, dead: bool = False, gone: bool = False, network: bool = False):
        super().__init__(reason)
        self.reason, self.wait, self.dead, self.gone, self.network = reason, wait, dead or gone, gone, network


@dataclass
class Route:
    """Denenebilecek bir model ve adresi."""
    url: str
    model: str
    key: str
    weak: bool = False
    ready: float = 0.0  # saat buna gelene kadar dinlendirilir
    failures: int = 0  # art arda
    reason: str = ""  # son sorun, yanıt gelince silinir
    dead: bool = False
    gone: bool = False
    json_mode: bool = True
    system_role: bool = True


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
        return _Trouble("bu hesabın ücretsiz katmanında kapalı", dead=True)
    if "insufficient_quota" in text:
        return _Trouble("hesabın kredisi bitmiş", dead=True)
    if daily or "per day" in text or wait > 900:
        return _Trouble(f"günlük istek hakkı doldu{count}", dead=True)
    if violations or wait:
        return _Trouble("dakikalık sınır doldu", wait=min(wait + 1, 90.0))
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
    """Birden çok modeli sırayla kullanan istemci.

    Yoğun olan (503) model kısa süre dinlendirilir ve hemen sıradaki denenir. Süresi dolunca yeniden ona dönülür,
    böylece iş ne bekleyerek ne de gereksiz yere zayıf modelle geçer.

    fallbacks: aynı adresteki yedek modeller. extra: başka servisler, (adres, model, key).
    batch: bir istekte gönderilecek altyazı satırı. Ücretsiz katmanda günlük istek sayısı çok az, token bol
    olduğu için büyük tutulur. Küçük yerel modellerde düşürülmeli.
    """

    def __init__(self, url: str, model: str, key: str, http=requests, sleep=time.sleep, fallbacks=(),
                 batch: int = 120, extra=(), clock=time.monotonic):
        url = url.rstrip("/")
        self.main = model
        self.routes = [Route(url, model, key)]
        self.routes += [Route(url, m, key, bool(_WEAK.search(m))) for m in dict.fromkeys(fallbacks) if m and m != model]
        self.routes += [Route(u.rstrip("/"), m, k, True) for u, m, k in extra]
        self.current = self.routes[0]
        self.http, self.sleep, self.clock = http, sleep, clock
        self.batch = batch
        self.requests = 0  # yanıtlanan istek sayısı
        self.tokens = 0  # bu nesneyle harcanan toplam token
        self.input_tokens = self.output_tokens = self.unpriced = 0
        self.warning = ""  # iş bitti ama bir adım eksik kaldıysa kullanıcıya gösterilecek not
        self.one_model = False  # True ise ilk yanıttan sonra model değişmez
        self.cancelled: Callable[[], bool] = lambda: False
        self.on_wait: Callable[[str], None] = lambda text: None

    @property
    def model(self) -> str:
        """Son yanıtı veren model."""
        return self.current.model

    def restart(self) -> None:
        """Yeni bölüm: hakkı biten modeller yeniden denenir, bu arada yenilenmiş olabilir."""
        self.warning, self.current = "", self.routes[0]
        for r in self.routes:
            r.dead = r.gone

    def _pick(self) -> tuple[Route, float]:
        """En uygun model ve ondan önce beklenecek süre."""
        alive = [r for r in self.routes if not r.dead]
        if self.one_model and self.requests:
            alive = [r for r in alive if r is self.current]
        if not alive:
            raise QuotaError(self._explain())
        left = {id(r): max(0.0, r.ready - self.clock()) for r in alive}
        best = min(alive, key=lambda r: left[id(r)] + (HOLD if r.weak else 0))
        return best, left[id(best)]

    def sidestep(self) -> None:
        """Sıradaki istek başka modele gitsin. Bir modelin reddettiği satırı diğeri çevirebiliyor."""
        if any(r is not self.current and not r.dead for r in self.routes) and not self.one_model:
            self.current.ready = self.clock() + HOLD + 20

    def _pause(self, seconds: float, route: Route) -> None:
        """Beklerken durdurma isteğini de dinler."""
        self.on_wait(f"{route.model}: {route.reason}, {seconds:.0f} sn sonra yeniden denenecek…")
        while seconds > 0:
            if self.cancelled():
                raise Cancelled()
            self.sleep(min(1, seconds))
            seconds -= 1
        route.ready = 0.0

    def _rest(self, route: Route, trouble: _Trouble) -> None:
        """Yanıt vermeyen modeli dinlendirir, sırada başkası varsa kullanıcıya söyler."""
        route.reason, route.dead, route.gone = trouble.reason, trouble.dead, trouble.gone
        route.failures += 1
        seconds = max(trouble.wait, COOL[min(route.failures, len(COOL)) - 1]) * random.uniform(1, 1.2)
        for r in self.routes:
            if r is route or (trouble.network and r.url == route.url):
                r.ready = self.clock() + seconds
        after, wait = self._pick()
        if after is not route and not wait:
            self.on_wait(f"{route.model}: {trouble.reason}. {after.model} deneniyor…")

    def models(self) -> list[str]:
        """Bu anahtarla kullanılabilen modeller. Anahtarı denemek için de kullanılır."""
        route = self.routes[0]
        try:
            r = self.http.get(f"{route.url}/models", headers=_headers(route), timeout=30)
        except requests.RequestException as exc:
            raise LLMError(f"Bağlantı kurulamadı ({type(exc).__name__}).") from None
        if r.status_code != 200:
            raise LLMError(f"Anahtar kabul edilmedi (HTTP {r.status_code}).")
        return sorted(str(m.get("id", "")).removeprefix("models/") for m in r.json().get("data", []))

    def _explain(self) -> str:
        """Kullanıcının ne yapacağını bilmesi için: hangi model neden yanıt vermedi, hak ne zaman yenilenir?"""
        bad = [r for r in self.routes if r.reason and not r.gone]
        text = "Hiçbir model yanıt vermedi." if len(bad) > 1 else f"LLM yanıt vermedi: {bad[0].reason if bad else '?'}."
        if any("günlük" in r.reason and "googleapis" in r.url for r in bad):
            text += f" Günlük hakların yenilenme saati: {next_reset()}."
        return text + "".join(f"\n• {r.model}: {r.reason}" for r in bad if len(bad) > 1)

    def image_json(self, system: str, text: str, frames: list[str]) -> dict:
        """Görsel veri yalnızca onaylanan ana uç noktaya gönderilir, yedeklere yönlendirilmez."""
        if self.cancelled():
            raise Cancelled()
        try:
            return self._request(self.routes[0], system, text, frames)
        except _Trouble as exc:
            raise LLMError(f"Görsel istek başarısız: {exc.reason}") from None

    def _request(self, route: Route, system: str, user: str, frames: list[str] | None = None) -> dict:
        if route.system_role:
            messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        else:
            messages = [{"role": "user", "content": f"{system}\n\n{user}"}]
        if frames:
            messages[-1]["content"] = [
                {"type": "text", "text": messages[-1]["content"]},
                *({"type": "image_url", "image_url": {"url": frame}} for frame in frames),
            ]
        body = {"model": route.model, "messages": messages}
        if route.json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            options = {"allow_redirects": False, "timeout": (10, 75)} if frames else {"timeout": TIMEOUT}
            r = self.http.post(f"{route.url}/chat/completions", json=body, headers=_headers(route), **options)
        except requests.ReadTimeout:
            raise _Trouble("zamanında yanıt vermedi", wait=120) from None  # zaten dakikalarca beklendi
        except requests.RequestException as exc:
            raise _Trouble(f"bağlantı kurulamadı ({type(exc).__name__})", network=True) from None
        code, main = r.status_code, route is self.routes[0]
        if code == 429:
            raise _quota_trouble(r)
        if code == 503:
            raise _Trouble("şu an çok yoğun (503)", wait=min(120.0, _retry_after(r)))
        if code >= 500:
            raise _Trouble(f"sunucu hatası {code}", wait=min(120.0, _retry_after(r)))
        if frames and code in (400, 415, 422):
            raise LLMError("Model görsel isteği kabul etmedi. Ayarlardan görüntü ve JSON destekleyen bir model seç.")
        if code == 400 and "api key" not in _text(r).lower():
            # Bazı modeller (ör. Gemma) JSON ayarını veya sistem mesajını kabul etmez, istem ikisi olmadan da yeterli
            if route.json_mode:
                route.json_mode = False
                return self._request(route, system, user)
            if route.system_role:
                route.system_role = False
                return self._request(route, system, user)
        if code in (400, 401, 403) and main:
            raise LLMError(f"LLM isteği reddedildi (HTTP {code}). API key ve model adını kontrol et.")
        if code == 404 and main:
            raise LLMError(f"'{route.model}' modeli bulunamadı. Ayarlardan model adını değiştir.")
        if code != 200:
            raise _Trouble(f"bu serviste kullanılamıyor (HTTP {code})", gone=True)
        self.requests += 1
        self.current, route.failures, route.reason = route, 0, ""
        try:
            data = r.json()
            usage = data.get("usage") or {}
            prompt = int(usage.get("prompt_tokens") or 0)
            reply = int(usage.get("completion_tokens") or 0)
            self.input_tokens += prompt
            self.output_tokens += reply
            self.tokens += int(usage.get("total_tokens") or prompt + reply)
            if not {"prompt_tokens", "completion_tokens"} <= usage.keys():
                self.unpriced += 1
            content = data["choices"][0]["message"].get("content")
            if not (content or "").strip():
                raise Refused("LLM boş yanıt verdi.")
            return parse_json(content)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise BadAnswer("LLM yanıt vermedi: yanıt geçerli JSON değildi.") from None

    def json(self, system: str, user: str, tries: int = 1) -> dict:
        """Yanıtı JSON olarak döner. Yoğun veya hakkı biten modelde sıradakine geçer, hepsi yoğunsa bekler.

        Yanıt JSON değilse tries kadar yeniden ister, sonra BadAnswer verir. İsteği küçültmek çağırana kalır.
        """
        waited, patience = 0.0, PATIENCE
        while True:
            if self.cancelled():
                raise Cancelled()
            route, wait = self._pick()
            if wait > 0:
                if waited + wait > patience:
                    raise LLMError(self._explain())
                self._pause(wait, route)
                waited += wait
                continue
            try:
                return self._request(route, system, user)
            except BadAnswer:
                tries -= 1
                if tries < 1:
                    raise
            except _Trouble as trouble:
                if trouble.network and not self.requests:
                    patience = 120.0  # hiç bağlanılamadıysa sorun büyük olasılıkla bilgisayarın internetinde
                self._rest(route, trouble)


def _headers(route: Route) -> dict:
    return {"Authorization": f"Bearer {route.key}"} if route.key else {}


def _text(r) -> str:
    try:
        return json.dumps(r.json())
    except ValueError:
        return ""


def parse_json(text: str) -> dict:
    """JSON ayarı olmayan modeller yanıtı kod bloğuna veya açıklamanın içine koyabilir."""
    try:
        value = json.loads(text)
    except ValueError:
        value = json.loads(text[text.index("{"):text.rindex("}") + 1])
    if not isinstance(value, dict):
        raise ValueError("JSON nesnesi bekleniyordu")
    return value
