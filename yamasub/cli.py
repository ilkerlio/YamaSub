"""Komut satırı.

python main.py                                       pencereyi açar
python main.py forum "One Piece"                     forumları dener (API key gerekmez)
python main.py cevir bolum1.mkv bolum2.mkv --anime "One Piece"
python main.py video bolum1.mkv --1080p              altyazıyı gömer, AI ile büyütür
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config, forums, oldsubs, pipeline, subs, video
from .glossary import Glossary
from .llm import LLM, QuotaError


def _forum(title: str) -> int:
    result, warnings = forums.read_all([title], None, lambda p, m: print(f"%{p} {m}"))
    for site, (topics, posts) in result.items():
        print(f"\n{site}: {len(topics)} konu, {len(posts)} yazı")
        print("\n".join(f"  - {t}" for t in topics))
        print("\n".join(f"    > {p.text[:100]}" for p in posts[len(posts) // 2:][:3]))
    print("\n".join(["", *warnings]))
    return 0 if any(p for _, p in result.values()) else 1


def _translate(files: list[str], title: str, use_x: bool, force: bool) -> int:
    settings = config.load()
    settings.use_x = settings.use_x and use_x
    llm = LLM(settings.llm_url, settings.llm_model, config.get_secret("llm_key"), **config.llm_options(settings))
    llm.on_wait = lambda text: print(f"  {text}")
    glossary, failed = Glossary(config.glossary_path()), 0
    library, anisub = oldsubs.Library(config.old_subs_path()), config.get_secret("anisub_token")
    for name in files:
        path = Path(name)
        if path.suffix.lower() not in subs.SUB_EXTS | subs.MEDIA_EXTS or path.stem.endswith(".tr"):
            print(f"atlandı: {path.name}")
            continue
        if not force and video.find_subtitle(path):
            print(f"zaten çevrilmiş: {path.name} (yeniden çevirmek için --yeniden)")
            continue
        print(path.name)
        llm.restart()
        try:
            out, doc, ev = pipeline.process_file(path, title, settings, llm, config.get_secret("x_token"), glossary,
                                                 _printer(), lambda: False, library=library, anisub_token=anisub)
        except QuotaError as exc:  # sonraki bölümler de aynı duvara çarpar
            failed += 1
            print(f"  YARIDA KALDI, aynı komut kaldığı yerden sürdürür.\n{exc}")
            break
        except Exception as exc:  # bir bölümün hatası diğerlerini durdurmasın
            failed += 1
            print(f"  HATA: {exc}")
            continue
        print(f"  yazıldı: {out.name} ({len(doc.cues)} satır, {len(ev.terms)} terim)")
        for note in filter(None, (pipeline.notes(doc), llm.warning)):
            print(f"  not: {note}")
    print(f"LLM: {llm.requests} istek, {llm.tokens} token")
    return 1 if failed else 0


def _printer():
    """Aynı aşamayı tekrar tekrar yazmayan ilerleme çıktısı."""
    last = [""]

    def show(p: int, m: str) -> None:
        stage = m.split(":")[0] + str(p // 5 if ":" in m else "")
        if stage != last[0]:
            last[0] = stage
            print(f"  %{p:<3} {m}", flush=True)
    return show


def _video(args) -> int:
    settings, failed = config.load(), 0
    mode = video.TRACK if args.ayri else video.BURN
    for name in args.dosyalar:
        path = Path(name)
        print(path.name)
        try:
            subtitle = Path(args.altyazi) if args.altyazi else video.find_subtitle(path)
            info = video.inspect(str(path))
            big = args.hd and video.full_hd(info) is not None
            if args.hd and not big:
                print("  video zaten 1080p, büyütülmeyecek")
            this = mode if subtitle else video.NONE
            model = video.pick_model(info, {"temiz": "clean", "hizli": "faithful"}.get(args.model, "")) if big else ""
            out = video.output_path(path, this, big)
            start = max(0.0, info.seconds / 2 - args.deneme) if args.deneme else 0.0
            job = video.Job(str(path), str(out), "", this, model, args.kalite, settings.audio_language, start,
                            args.deneme)
            result = video.make(job, str(subtitle or ""), settings.look(), _printer(), lambda: False)
        except Exception as exc:  # bir videonun hatası diğerlerini durdurmasın
            failed += 1
            print(f"  HATA: {exc}")
            continue
        speed = f", {result.fps:.1f} kare/sn, {result.engine}" if result.fps else ""
        print(f"  yazıldı: {out.name} ({video.duration(result.seconds)}{speed})")
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="main.py", description="YamaSub: anime altyazısı")
    commands = parser.add_subparsers(dest="command", required=True)
    f = commands.add_parser("forum", help="forumları dener")
    f.add_argument("anime")
    c = commands.add_parser("cevir", help="bölümleri baştan sona işler")
    c.add_argument("dosyalar", nargs="+")
    c.add_argument("--anime", default="", help="romaji veya İngilizce adı")
    c.add_argument("--x", action="store_true", help="ücretli X aramasını da kullan")
    c.add_argument("--yeniden", action="store_true", help="çevrilmiş dosyaları da çevir")
    v = commands.add_parser("video", help="altyazıyı videoya ekler, istenirse AI ile 1080p'ye büyütür")
    v.add_argument("dosyalar", nargs="+")
    v.add_argument("--altyazi", default="", help="verilmezse videonun yanındaki ad.tr.ass veya ad.tr.srt")
    v.add_argument("--1080p", dest="hd", action="store_true", help="AI ile büyüt")
    v.add_argument("--model", choices=("temiz", "hizli"), help="temiz: Real-ESRGAN, hizli: ArtCNN")
    v.add_argument("--ayri", action="store_true", help="gömme, kapatılabilir parça olarak ekle (.mkv)")
    v.add_argument("--kalite", choices=tuple(video.QUALITY), default="normal")
    v.add_argument("--deneme", type=float, default=0, metavar="SANİYE", help="ortadan kısa bir parça")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.command == "forum":
        return _forum(args.anime)
    if args.command == "video":
        return _video(args)
    return _translate(args.dosyalar, args.anime, args.x, args.yeniden)
