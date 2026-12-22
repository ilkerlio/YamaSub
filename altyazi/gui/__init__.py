"""Masaüstü arayüzü (PySide6)."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication


def main(args: list[str] | None = None) -> None:
    from .window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Altyazı Asistanı")
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    window.offer_recovery()
    if args and Path(args[0]).is_file():
        window.load_path(Path(args[0]))
    sys.exit(app.exec())
