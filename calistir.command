#!/bin/bash
# macOS: Terminal'e "bash " yazip bu dosyayi pencereye surukle ve Enter'a bas.
cd "$(dirname "$0")" || exit 1
PY=""
for p in python3.12 python3.13 python3.11 python3; do
  if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 13))' 2>/dev/null; then
    PY="$p"; break
  fi
done
if [ ! -x .venv/bin/python ]; then
  if [ -z "$PY" ]; then echo "Python 3.12 bulunamadi. python.org adresinden kur, sonra tekrar dene."; exit 1; fi
  echo "Ilk kurulum yapiliyor, birkac dakika surebilir..."
  "$PY" -m venv .venv || exit 1
fi
if ! cmp -s requirements.txt .venv/kuruldu.txt; then
  .venv/bin/python -m pip install -r requirements.txt || { echo "Kurulum basarisiz oldu."; exit 1; }
  cp requirements.txt .venv/kuruldu.txt
fi
if [ "$1" = "--forum" ]; then
  read -r -p "Anime adi: " AD
  exec .venv/bin/python main.py --forum "$AD"
fi
exec .venv/bin/python main.py "$@"
