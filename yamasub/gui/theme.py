"""İki renk şeması. Diyaloglar ve düzenleme alanları da Qt paletini izler."""

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


def apply(dark):
    app = QApplication.instance()
    app.setStyle("Fusion")
    if dark:
        bg, base, alt, fill, border = "#10131d", "#181d2a", "#1c2230", "#252c3d", "#343c52"
        text, sub, accent, mark, focus = "#ebeffa", "#9daac3", "#ada2ff", "#6a54d8", "#413a72"
    else:
        bg, base, alt, fill, border = "#eff2f7", "#ffffff", "#f6f8fd", "#e9edf7", "#ccd4e3"
        text, sub, accent, mark, focus = "#172138", "#54647f", "#5240b7", "#5644c0", "#504d97"
    pal = app.style().standardPalette()
    for role, color in (
        (QPalette.Window, bg),
        (QPalette.WindowText, text),
        (QPalette.Text, text),
        (QPalette.Base, base),
        (QPalette.AlternateBase, alt),
        (QPalette.Button, fill),
        (QPalette.ButtonText, text),
        (QPalette.ToolTipBase, base),
        (QPalette.ToolTipText, text),
        (QPalette.PlaceholderText, sub),
        (QPalette.Highlight, focus),
        (QPalette.HighlightedText, "#ffffff"),
        (QPalette.Link, accent),
        (QPalette.Accent, mark),
    ):
        pal.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(sub))
    app.setPalette(pal)
    app.setStyleSheet(f"""
    QWidget {{ font-size:13px }}
    QMainWindow, QDialog {{background:{bg}}}
    QToolTip {{background:{base}; color:{text}; border:1px solid {border};padding:5px}}
    QMenu {{background:{base}; color:{text};padding:4px;border:1px solid {border}}}
    QMenu::item {{padding:5px 26px 5px 12px}}
    QMenu::item:selected {{ background:{focus};color:white }}
    QLabel#brand {{font-size:17px;font-weight:750;letter-spacing:-0.4px}}
    QLabel#hint, QStatusBar QLabel {{color:{sub};font-size:12px}}
    QLabel#metric {{color:{accent};font-weight:600;font-size:12px}}
    QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit, QTextBrowser, QListWidget, QTableWidget
    {{ background:{base}; border:1px solid {border};border-radius:6px;selection-background-color:{focus};selection-color:white }}
    QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{padding:5px 7px;min-height:17px}}
    QComboBox QLineEdit, QTableWidget QLineEdit {{border:none; padding:0px}}
    QComboBox {{padding-right:18px}}
    QComboBox::drop-down {{width:17px}}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{border-color:{accent}}}
    QPushButton {{background:{fill}; color:{text};border:1px solid {border}; border-radius:6px; padding:6px 10px;min-height:16px;font-weight:550}}
    QPushButton:hover {{border-color:{accent}}}
    QPushButton:pressed, QPushButton:checked {{background:{focus};color:white}}
    QPushButton#main, QPushButton#main:enabled {{background:{mark};border-color:{mark};color:white;font-weight:650}}
    QPushButton#main:hover {{background:#7963e8}}
    QPushButton:disabled, QPushButton#main:disabled {{background:{base};color:{sub};border-color:{border}}}
    QTableWidget {{gridline-color:{border};outline:none;alternate-background-color:{alt}}}
    QTableWidget::item {{padding:4px 6px;border-bottom:1px solid {border}}}
    QTableWidget::item:selected {{background:{focus};color:white}}
    QHeaderView::section {{border:none;background:{fill};padding:7px 6px;color:{sub};font-weight:600;font-size:12px}}
    QTabWidget::pane {{border:1px solid {border};border-radius:6px}}
    QTabBar::tab {{color:{sub};padding:7px 11px;border-bottom:2px solid transparent;font-weight:600}}
    QTabBar::tab:selected {{color:{accent};border-bottom:2px solid {accent}}}
    QTabBar::tab:hover {{color:{text}}}
    QListWidget::item {{padding:6px 5px}}
    QSplitter::handle {{background:transparent;width:8px;height:8px}}
    QStatusBar::item {{border:none}}
    QProgressBar {{border-radius:5px;background:{base};color:{text};text-align:center}}
    QProgressBar::chunk {{background:{mark};border-radius:4px}}
    QSlider::groove:horizontal {{height:4px; background:{border};border-radius:2px}}
    QSlider::sub-page:horizontal {{background:{accent}}}
    QSlider::handle:horizontal {{background:{mark};width:12px;margin:-4px 0;border-radius:6px}}
    QScrollBar:vertical {{background:{base};width:10px;margin:0}}
    QScrollBar::handle:vertical {{background:{border};min-height:24px;border-radius:4px}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0}}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:none}}
    """)
