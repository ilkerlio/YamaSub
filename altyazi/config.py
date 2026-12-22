"""Ayarlar. Gizli anahtarlar dosyaya değil, işletim sisteminin kasasına yazılır."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

SERVICE = "AltyaziAsistani"
# Kasadaki ad -> kasa yoksa bakılacak ortam değişkeni
SECRETS = {"llm_key": "LLM_API_KEY", "x_token": "X_BEARER_TOKEN"}
_session: dict[str, str] = {}
# Ücretsiz katmanda her modelin günlük hakkı ayrıdır. Önce kaliteli ama hakkı az olanlar, sonda hakkı bol olanlar.
DEFAULT_FALLBACKS = "gemini-3.6-flash, gemini-4-hydrogen, gemini-3.5-flash-lite, gemini-3.1-flash-lite"
_OLD_FALLBACKS = "gemini-3.6-flash, gemini-3.5-flash-lite"  # 1.1.0'ın varsayılanı


@dataclass
class Settings:
    llm_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    llm_model: str = "gemini-3.8-flash"
    fallback_models: str = DEFAULT_FALLBACKS  # asıl model yanıt vermezse sırayla denenir
    batch_lines: int = 120  # bir istekte gönderilecek altyazı satırı
    honorifics: bool = True  # Japonca saygı eklerini olduğu gibi yaz: Nami-san
    whisper_model: str = "large-v3-turbo"
    audio_language: str = "ja"
    use_x: bool = True
    use_anilist: bool = True
    use_forums: bool = True
    x_budget_usd: float = 1.0
    x_price_per_post: float = 0.005
    max_terms: int = 15
    min_mentions: int = 5
    name_hints: bool = False  # deneysel: bazı modeller sessizliğe bu adları uydurabiliyor
    prefer_embedded: bool = False  # toplu işlemde videodaki hazır altyazıyı kullan
    bilingual: bool = False
    extra_prompt: str = ""

    def fallbacks(self) -> list[str]:
        return [m.strip() for m in self.fallback_models.split(",") if m.strip()]


def config_path() -> Path:
    base = os.environ.get("APPDATA") or os.path.join(Path.home(), ".config")
    return Path(base) / SERVICE / "ayarlar.json"


def topic_cache_path() -> Path:
    return config_path().with_name("konular.json")


def glossary_path() -> Path:
    return config_path().with_name("sozlukler.json")


def autosave_path() -> Path:
    return config_path().with_name("otomatik.altyazi")


def load() -> Settings:
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    if raw.get("fallback_models") == _OLD_FALLBACKS:
        raw["fallback_models"] = DEFAULT_FALLBACKS
    known = {f.name for f in fields(Settings)}
    return Settings(**{k: v for k, v in raw.items() if k in known})


def save(settings: Settings) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")


def get_secret(name: str) -> str:
    if name in _session:
        return _session[name]
    try:
        import keyring

        value = keyring.get_password(SERVICE, name)
    except Exception:  # kasa bulunamadı
        value = None
    return value or os.environ.get(SECRETS[name], "")


def set_secret(name: str, value: str) -> bool:
    """Kasaya yazar. Kasa yoksa yalnızca bu oturumda tutar ve False döner."""
    value = value.strip()
    _session[name] = value
    try:
        import keyring

        keyring.set_password(SERVICE, name, value)
        return True
    except Exception:
        return False
