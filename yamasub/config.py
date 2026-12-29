"""Ayarlar. Gizli anahtarlar dosyaya değil, işletim sisteminin kasasına yazılır."""

from __future__ import annotations

import json
import os
from contextlib import suppress
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .style import Look, SongLook

SERVICE = "YamaSub"
OLD_SERVICE = "AltyaziAsistani"  # 1.5.0'dan önceki ad, ayarları ve anahtarları yeni ada taşınır
# Kasadaki ad -> kasa yoksa bakılacak ortam değişkeni
SECRETS = {"llm_key": "LLM_API_KEY", "x_token": "X_BEARER_TOKEN", "backup_key": "BACKUP_LLM_API_KEY",
           "anisub_token": "ANISUB_TOKEN"}
_session: dict[str, str] = {}
# Ücretsiz katmanda her modelin günlük hakkı ayrıdır. Önce kaliteli ama hakkı az olanlar, sonda hakkı bol olanlar.
DEFAULT_FALLBACKS = "gemini-3.6-flash, gemini-4-hydrogen, gemini-3.5-flash-lite, gemini-3.1-flash-lite, gemma-4-31b-it"
_OLD_FALLBACKS = ("gemini-3.6-flash, gemini-3.5-flash-lite",  # önceki sürümlerin varsayılanları
                  "gemini-3.6-flash, gemini-4-hydrogen, gemini-3.5-flash-lite, gemini-3.1-flash-lite")


@dataclass
class Settings:
    llm_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    llm_model: str = "gemini-3.8-flash"
    fallback_models: str = DEFAULT_FALLBACKS  # asıl model yanıt vermezse sırayla denenir
    batch_lines: int = 120  # bir istekte gönderilecek altyazı satırı
    backup_url: str = ""  # Google'ın sunucuları tıkanınca kullanılacak ikinci servis, örneğin OpenRouter
    backup_model: str = ""
    honorifics: bool = True  # Japonca saygı eklerini olduğu gibi yaz: Nami-san
    whisper_model: str = "large-v3-turbo"
    audio_language: str = "ja"
    use_x: bool = True
    use_anilist: bool = True
    use_forums: bool = True
    use_old_subs: bool = True  # eski Türkçe çevirilerdeki kullanım
    x_budget_usd: float = 1.0
    x_price_per_post: float = 0.005
    max_terms: int = 15
    min_mentions: int = 5
    name_hints: bool = False  # deneysel: bazı modeller sessizliğe bu adları uydurabiliyor
    prefer_embedded: bool = False  # toplu işlemde videodaki hazır altyazıyı kullan
    bilingual: bool = False
    # Altyazının görünümü, 1080p görüntüye göre piksel
    font: str = Look.font
    font_size: int = Look.size
    letter_spacing: float = Look.spacing
    outline: float = Look.outline
    blur: float = Look.blur
    bottom_margin: int = Look.margin
    # Opening ve ending yazısı
    songs: bool = True  # şarkıları bul, üstte Latin harfli sözü, altta çevirisini yaz
    song_font: str = SongLook.font
    song_size: int = SongLook.size
    song_color: str = SongLook.color
    song_edge: str = SongLook.edge
    song_outline: float = SongLook.outline
    song_margin: int = SongLook.margin
    subtitle_format: str = "ass"  # videodan çıkan altyazı: ass font ve boyutu taşır, srt taşımaz
    # Video oluşturma penceresindeki son seçimler
    video_mode: str = "burn"
    video_upscale: bool = True
    video_model: str = ""  # boşsa videonun çözünürlüğüne göre
    video_quality: str = "normal"
    extra_prompt: str = ""
    dark_mode: bool = True
    vision_model: str = ""
    input_rate: float = 0.0
    output_rate: float = 0.0

    def look(self) -> Look:
        song = SongLook(self.song_font, self.song_size, self.song_color, self.song_edge, self.song_outline,
                        self.song_margin)
        return Look(self.font, self.font_size, self.letter_spacing, self.outline, self.blur, self.bottom_margin, song)

    def fallbacks(self) -> list[str]:
        return [m.strip() for m in self.fallback_models.split(",") if m.strip()]


def _folder() -> Path:
    """Ayar klasörü. Eski adla açılmışsa bütünüyle taşınır, çünkü indirilen ses modeli de içindedir."""
    base = Path(os.environ.get("APPDATA") or Path.home() / ".config")
    new, old = base / SERVICE, base / OLD_SERVICE
    if old.is_dir() and not new.exists():
        try:
            old.rename(new)
        except OSError:  # Windows'ta bir dosyası açık olabilir, sonraki açılışta taşınır
            return old
    return new


def config_path() -> Path:
    return _folder() / "ayarlar.json"


def topic_cache_path() -> Path:
    return config_path().with_name("konular.json")


def glossary_path() -> Path:
    return config_path().with_name("sozlukler.json")


def old_subs_path() -> Path:
    return config_path().with_name("eski-ceviriler")


def songs_path() -> Path:
    return config_path().with_name("sarkilar")


def engine_path() -> Path:
    return config_path().with_name("video-hizi.json")


def autosave_path() -> Path:
    return config_path().with_name("otomatik.altyazi")


def load() -> Settings:
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    if raw.get("fallback_models") in _OLD_FALLBACKS:
        raw["fallback_models"] = DEFAULT_FALLBACKS
    known = {f.name for f in fields(Settings)}
    return Settings(**{k: v for k, v in raw.items() if k in known})


def save(settings: Settings) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")


def _stored(name: str) -> str | None:
    import keyring

    value = keyring.get_password(SERVICE, name)
    if value is None and (old := keyring.get_password(OLD_SERVICE, name)):
        with suppress(Exception):
            keyring.set_password(SERVICE, name, old)
        return old
    return value


def get_secret(name: str) -> str:
    if name in _session:
        return _session[name]
    try:
        value = _stored(name)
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


def llm_options(s: Settings) -> dict:
    """LLM istemcisinin yedeklerle ilgili ayarları."""
    key = get_secret("backup_key")
    local = any(host in s.backup_url for host in ("localhost", "127.0.0.1"))
    extra = [(s.backup_url, s.backup_model, key)] if s.backup_url and s.backup_model and (key or local) else []
    return {"fallbacks": s.fallbacks(), "batch": s.batch_lines, "extra": extra}
