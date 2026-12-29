"""Oturum için yerel performans ve tahmini API tüketimi."""

import ctypes
import os
import plistlib
import shutil
import subprocess
import sys
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QFormLayout, QLabel


def gpu():
    """Sağlayıcı raporluyorsa cihaz toplamı, süreç bazında değil."""
    try:
        if sys.platform == "darwin":
            data = subprocess.check_output(
                ["/usr/sbin/ioreg", "-a", "-r", "-d", "1", "-c", "IOAccelerator"],
                stderr=subprocess.DEVNULL,
                timeout=0.5,
            )
            for device in plistlib.loads(data):
                stats = device.get("PerformanceStatistics", {})
                for k in ("Device Utilization %", "GPU Activity(%)"):
                    if k in stats:
                        return f"%{float(stats[k]):.0f}"
        elif exe := shutil.which("nvidia-smi"):
            value = subprocess.check_output(
                [exe, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                stderr=subprocess.DEVNULL,
                timeout=0.6,
            )
            return f"%{int(value.splitlines()[0])}"
    except (OSError, ValueError, IndexError, subprocess.SubprocessError, plistlib.InvalidFileException):
        pass
    return "Ölçüm yok"


def memory():
    try:
        if sys.platform == "darwin":
            system = ctypes.CDLL(None)
            task = ctypes.c_uint32.in_dll(system, "mach_task_self_")
            count = ctypes.c_uint32(12)
            buf = (ctypes.c_uint64 * 8)()
            if system.task_info(task.value, 20, ctypes.byref(buf), ctypes.byref(count)) == 0:
                return f"{buf[1] / 1048576:.0f} MB"
        if sys.platform.startswith("linux"):
            with open("/proc/self/statm") as f:
                return f"{int(f.read().split()[1]) * os.sysconf('SC_PAGE_SIZE') / 1048576:.0f} MB"
        if sys.platform == "win32":
            counters = (ctypes.c_size_t * 12)()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(counters), ctypes.sizeof(counters)
            ):
                amount = ctypes.c_size_t.from_buffer(counters, 8 + ctypes.sizeof(ctypes.c_size_t)).value
                return f"{amount / 1048576:.0f} MB"
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    return "Ölçüm yok"


class MeterDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("Oturum ve maliyet")
        self.setMinimumWidth(420)
        self.owner = owner
        form = QFormLayout(self)
        self.labels = []
        for k in (
            "LLM isteği",
            "Toplam token",
            "Giriş / çıkış",
            "Tahmini maliyet",
            "İşlemci (tek çekirdek)",
            "Uygulama belleği",
            "GPU (sistem)",
        ):
            value = QLabel("…", objectName="metric")
            self.labels.append(value)
            form.addRow(k, value)
        form.addRow(
            QLabel(
                "Ana penceredeki tamamlanan istekler sayılır. Toplu işlem ve X hariçtir. "
                "Stüdyo ayarlarındaki token tarifesi kullanılır. Model, önbellek ve görsel ücretleri farklı olabilir.",
                wordWrap=True,
            )
        )
        self.cpu, self.last = time.process_time(), time.monotonic()
        self.timer = QTimer(self, interval=1800)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def refresh(self):
        usage = self.owner.usage
        now, cpu = time.monotonic(), time.process_time()
        speed = (cpu - self.cpu) / max(0.05, now - self.last)
        self.cpu, self.last = cpu, now
        price = f"{usage.dollars:.6f} USD" if usage.requests > usage.unknown else "Tarife veya veri yok"
        if usage.unknown:
            price += f"  ({usage.unknown} hesaplanamadı)"
        values = [
            str(usage.requests),
            str(usage.tokens),
            f"{usage.prompt} / {usage.reply}",
            price,
            f"%{speed * 100:.0f}",
            memory(),
            gpu(),
        ]
        for label, value in zip(self.labels, values, strict=True):
            label.setText(value)
