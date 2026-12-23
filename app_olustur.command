#!/bin/bash
# macOS: tek basina acilan "YamaSub.app" uretir.
cd "$(dirname "$0")" || exit 1
bash calistir.command --check || exit 1
.venv/bin/python -m pip install pyinstaller || exit 1
.venv/bin/pyinstaller --noconfirm --windowed --name YamaSub --icon yamasub/simge/yamasub.icns --osx-bundle-identifier io.github.ilkerlio.yamasub \
  --collect-data faster_whisper --add-data yamasub/simge:yamasub/simge --add-data yamasub/fontlar:yamasub/fontlar --add-data yamasub/modeller:yamasub/modeller \
  --collect-all imageio_ffmpeg --collect-all janome \
  --collect-submodules keyring.backends --copy-metadata keyring main.py || exit 1
echo; echo "Hazir: dist/YamaSub.app (Uygulamalar klasorune surukleyebilirsin)"
