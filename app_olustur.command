#!/bin/bash
# macOS: tek basina acilan "Altyazi Asistani.app" uretir.
cd "$(dirname "$0")" || exit 1
bash calistir.command --check || exit 1
.venv/bin/python -m pip install pyinstaller || exit 1
.venv/bin/pyinstaller --noconfirm --windowed --name "Altyazi Asistani" --collect-data faster_whisper \
  --collect-submodules keyring.backends --copy-metadata keyring main.py || exit 1
echo; echo "Hazir: dist/Altyazi Asistani.app (Uygulamalar klasorune surukleyebilirsin)"
