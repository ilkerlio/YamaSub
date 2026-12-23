"""Masaüstü arayüzü (PySide6)."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication

from .. import __version__

ICONS = Path(__file__).parent.parent / "simge"
ACCENT = QColor("#5a50d6")


def dress(app: QApplication) -> None:
    """Programın adı, simgesi ve vurgu rengi."""
    if sys.platform == "win32":  # görev çubuğunda Python'un değil programın simgesi görünsün
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ilkerlio.YamaSub")
    app.setApplicationName("YamaSub")
    app.setApplicationVersion(__version__)
    # macOS simgeyi Dock'a olduğu gibi koyar, kenar boşluğu resmin içinde olmalı
    app.setWindowIcon(QIcon(str(ICONS / ("yamasub-mac.png" if sys.platform == "darwin" else "yamasub.ico"))))
    app.setStyle("Fusion")
    palette = QPalette()  # yalnızca bu üç renk sabitlenir, gerisi sistemin açık veya koyu temasından gelir
    palette.setColor(QPalette.Highlight, ACCENT)
    palette.setColor(QPalette.Accent, ACCENT)
    palette.setColor(QPalette.HighlightedText, Qt.white)
    app.setPalette(palette)


def main(args: list[str] | None = None) -> None:
    from .window import MainWindow

    app = QApplication(sys.argv[:1])
    dress(app)
    window = MainWindow()
    window.show()
    window.offer_recovery()
    if args and Path(args[0]).is_file():
        window.load_path(Path(args[0]))
    sys.exit(app.exec())
