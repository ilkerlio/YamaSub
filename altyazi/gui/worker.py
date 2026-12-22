"""Uzun işleri arayüzü dondurmadan yapan iş parçacığı."""

from __future__ import annotations

import traceback

from PySide6.QtCore import QThread, Signal

from ..llm import LLMError
from ..sources import SourceError
from ..subs import Cancelled


class Worker(QThread):
    progress = Signal(int, str)
    partial = Signal(object)  # iş sürerken gelen ara sonuç
    done = Signal(object)
    failed = Signal(str)  # boş metin: kullanıcı durdurdu

    def __init__(self, job, parent=None):
        """job(progress, cancelled, partial) -> sonuç"""
        super().__init__(parent)
        self.job = job

    def run(self):
        try:
            result = self.job(self.progress.emit, self.isInterruptionRequested, self.partial.emit)
        except Cancelled:
            self.failed.emit("")
        except (LLMError, SourceError, ValueError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # arayüz çökmesin, hatayı göster
            traceback.print_exc()
            self.failed.emit(f"Beklenmeyen hata: {type(exc).__name__}: {exc}")
        else:
            self.done.emit(result)
