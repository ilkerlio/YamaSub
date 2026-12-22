"""Komut satırı.

python main.py                                       pencereyi açar
python main.py forum "One Piece"                     forumları dener (API key gerekmez)
python main.py cevir bolum1.mkv bolum2.mkv --anime "One Piece"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config, forums, pipeline, subs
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
    llm = LLM(settings.llm_url, settings.llm_model, config.get_secret("llm_key"),
              fallbacks=settings.fallbacks(), batch=settings.batch_lines)
    llm.on_wait = lambda text: print(f"  {text}")
    glossary, failed = Glossary(config.glossary_path()), 0
    for name in files:
        path = Path(name)
        if path.suffix.lower() not in subs.SUB_EXTS | subs.MEDIA_EXTS or path.stem.endswith(".tr"):
            print(f"atlandı: {path.name}")
            continue
        if not force and any(path.with_name(f"{path.stem}.tr{e}").exists() for e in subs.SUB_EXTS):
            print(f"zaten çevrilmiş: {path.name} (yeniden çevirmek için --yeniden)")
            continue
        last = [""]

        def show(p: int, m: str) -> None:
            if m != last[0]:
                last[0] = m
                print(f"  %{p:<3} {m}")

        print(path.name)
        llm.restart()
        try:
            out, doc, ev = pipeline.process_file(path, title, settings, llm, config.get_secret("x_token"), glossary,
                                                 show, lambda: False)
        except QuotaError as exc:  # sonraki bölümler de aynı duvara çarpar
            failed += 1
            print(f"  YARIDA KALDI, aynı komut kaldığı yerden sürdürür.\n{exc}")
            break
        except Exception as exc:  # bir bölümün hatası diğerlerini durdurmasın
            failed += 1
            print(f"  HATA: {exc}")
            continue
        print(f"  yazıldı: {out.name} ({len(doc.cues)} satır, {len(ev.terms)} terim)")
        if llm.warning:
            print(f"  not: {llm.warning}")
    print(f"LLM: {llm.requests} istek, {llm.tokens} token")
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="main.py", description="Altyazı Asistanı")
    commands = parser.add_subparsers(dest="command", required=True)
    f = commands.add_parser("forum", help="forumları dener")
    f.add_argument("anime")
    c = commands.add_parser("cevir", help="bölümleri baştan sona işler")
    c.add_argument("dosyalar", nargs="+")
    c.add_argument("--anime", default="", help="romaji veya İngilizce adı")
    c.add_argument("--x", action="store_true", help="ücretli X aramasını da kullan")
    c.add_argument("--yeniden", action="store_true", help="çevrilmiş dosyaları da çevir")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.command == "forum":
        return _forum(args.anime)
    return _translate(args.dosyalar, args.anime, args.x, args.yeniden)
