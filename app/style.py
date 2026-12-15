"""Tema gelap industrial: satu aksen teal, merah hanya untuk STOP/fault, kuning untuk peringatan."""

from pathlib import Path

ICONS = (Path(__file__).resolve().parent / "icons").as_posix()

BG = "#0f161a"
PANEL = "#162127"
BORDER = "#2b3a41"
TEXT = "#e3edef"
MUTED = "#8ea2a8"
ACCENT = "#3fd0b8"
WARN = "#f2c14e"
DANGER = "#e05a5f"
PLOT_BG = "#111b20"

# Badge state (latar, teks, garis) dengan nada redup palet versi lama:
# IDLE, RUNNING, REVERSING, TUNING, FAULT, dan offline (None).
BADGE = {
    0: ("#1f2c31", "#9fb3b8", "#324248"),
    1: ("#21413e", "#adf6e5", "#406761"),
    2: ("#40361c", "#ffd98a", "#7a6430"),
    3: ("#40361c", "#ffd98a", "#7a6430"),
    4: ("#48252c", "#ffc8c6", "#c0555c"),
    None: ("#172328", "#5d6f75", "#2b3a41"),
}

STYLE = f"""
QWidget {{ background:{BG}; color:{TEXT}; font:10pt 'Segoe UI'; }}
QToolTip {{ background:{PANEL}; color:{TEXT}; border:1px solid {BORDER}; padding:4px; }}
QFrame#panel, QGroupBox {{ background:{PANEL}; border:1px solid {BORDER}; border-radius:8px; }}
QGroupBox {{ margin-top:10px; padding:4px 4px 0px 4px; font-weight:600; }}
QGroupBox::title {{ subcontrol-origin:margin; left:10px; padding:0 4px; color:{MUTED}; }}
QFrame#panel QLabel, QGroupBox QLabel {{ background:transparent; }}
QLabel#title {{ font-size:16pt; font-weight:650; }}
QLabel#rpm {{ font-size:28pt; font-weight:650; color:{ACCENT}; background:transparent; }}
QLabel#sub {{ color:{MUTED}; background:transparent; }}
QLabel#badge {{ border-radius:11px; padding:3px 12px; font-weight:650; }}
QLabel#status {{ padding:6px 10px; border-top:1px solid {BORDER}; color:{MUTED}; }}
QLabel#status[level="ok"] {{ color:{ACCENT}; }}
QLabel#status[level="warn"] {{ color:{WARN}; }}
QLabel#status[level="error"] {{ color:{DANGER}; }}
QLineEdit, QDoubleSpinBox, QComboBox {{ background:#1b2930; border:1px solid {BORDER};
    border-radius:4px; padding:2px 6px; min-height:20px;
    selection-background-color:#2a5650; selection-color:{TEXT}; }}
QLineEdit:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color:{ACCENT}; }}
QDoubleSpinBox:disabled, QComboBox:disabled, QLineEdit:disabled {{ color:#4e5f65; border-color:#202c31; }}
/* Isian angka: ^ dan v bertumpuk di kanan, di dalam kotak. Roda mouse juga mengubah nilai. */
QDoubleSpinBox {{ padding-right:20px; }}
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ subcontrol-origin:border; width:16px;
    background:transparent; border:none; border-left:1px solid {BORDER}; }}
QDoubleSpinBox::up-button {{ subcontrol-position:top right; border-top-right-radius:4px; }}
QDoubleSpinBox::down-button {{ subcontrol-position:bottom right; border-bottom-right-radius:4px; }}
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{ background:#2a5650; }}
QDoubleSpinBox::up-button:pressed, QDoubleSpinBox::down-button:pressed {{ background:#143230; }}
QDoubleSpinBox::up-arrow {{ image:url({ICONS}/up.svg); width:9px; height:9px; }}
QDoubleSpinBox::down-arrow {{ image:url({ICONS}/down.svg); width:9px; height:9px; }}
QDoubleSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:off {{ image:url({ICONS}/up_dim.svg); }}
QDoubleSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:off {{ image:url({ICONS}/down_dim.svg); }}
/* Tombol timbul: garis bawah tebal. Saat ditekan garis tebal pindah ke atas, jadi
   tombol dan teksnya turun 2 px seperti tombol fisik. Tanpa animasi kedip. */
QPushButton {{ background:#21413e; color:#adf6e5; border:1px solid #406761;
    border-bottom:3px solid #142b28; border-radius:5px; padding:5px 12px; min-height:22px; }}
QPushButton:hover {{ background:#2a5650; border-color:{ACCENT}; border-bottom-color:#142b28; }}
QPushButton:pressed {{ background:#143230; border-top:3px solid #0d1f1d; border-bottom:1px solid #406761; }}
QPushButton:disabled {{ background:#18242a; color:#4e5f65; border-color:#202c31; }}
QPushButton#run {{ font-size:12pt; font-weight:700; min-height:30px; }}
QPushButton#run[running="true"] {{ background:#7a2a30; color:#ffd9d7; border-color:#c0555c;
    border-bottom:3px solid #3d1418; }}
QPushButton#run[running="true"]:hover {{ background:#923840; }}
QPushButton#run[running="true"]:pressed {{ background:#4f1a1f; border-top:3px solid #2b0d10;
    border-bottom:1px solid #c0555c; }}
QTabWidget::pane {{ border:1px solid {BORDER}; border-radius:8px; background:{PANEL}; }}
QTabBar::tab {{ background:{BG}; color:{MUTED}; padding:6px 16px; border:1px solid {BORDER};
    border-bottom:none; border-top-left-radius:6px; border-top-right-radius:6px; }}
QTabBar::tab:selected {{ background:{PANEL}; color:{TEXT}; }}
QTableWidget {{ background:{PANEL}; gridline-color:{BORDER}; border:1px solid {BORDER}; }}
QHeaderView::section {{ background:#1b2930; color:{MUTED}; border:none; padding:4px; }}
QPlainTextEdit {{ background:#121c21; border:1px solid {BORDER}; border-radius:4px; }}
QCheckBox {{ background:transparent; }}
QScrollArea {{ border:none; }}
"""
