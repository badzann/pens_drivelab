"""Tema gelap industrial: satu aksen teal, merah hanya untuk STOP/fault, kuning untuk peringatan."""

BG = "#0f161a"
PANEL = "#162127"
BORDER = "#2b3a41"
TEXT = "#e3edef"
MUTED = "#8ea2a8"
ACCENT = "#3fd0b8"
WARN = "#f2c14e"
DANGER = "#e05a5f"
PLOT_BG = "#111b20"

# Warna badge per state firmware (IDLE, RUNNING, REVERSING, TUNING, FAULT) + offline.
STATE_COLORS = {0: MUTED, 1: ACCENT, 2: WARN, 3: WARN, 4: DANGER, None: "#55666c"}

STYLE = f"""
QWidget {{ background:{BG}; color:{TEXT}; font:10pt 'Segoe UI'; }}
QToolTip {{ background:{PANEL}; color:{TEXT}; border:1px solid {BORDER}; padding:4px; }}
QFrame#panel, QGroupBox {{ background:{PANEL}; border:1px solid {BORDER}; border-radius:8px; }}
QGroupBox {{ margin-top:12px; padding:6px 4px 2px 4px; font-weight:600; }}
QGroupBox::title {{ subcontrol-origin:margin; left:10px; padding:0 4px; color:{MUTED}; }}
QFrame#panel QLabel, QGroupBox QLabel {{ background:transparent; }}
QLabel#title {{ font-size:16pt; font-weight:650; }}
QLabel#rpm {{ font-size:30pt; font-weight:650; color:{ACCENT}; background:transparent; }}
QLabel#sub {{ color:{MUTED}; background:transparent; }}
QLabel#badge {{ border-radius:11px; padding:3px 12px; font-weight:650; color:{BG}; }}
QLabel#status {{ padding:6px 10px; border-top:1px solid {BORDER}; color:{MUTED}; }}
QLabel#status[level="ok"] {{ color:{ACCENT}; }}
QLabel#status[level="warn"] {{ color:{WARN}; }}
QLabel#status[level="error"] {{ color:{DANGER}; }}
QLineEdit, QDoubleSpinBox, QComboBox {{ background:#1b2930; border:1px solid {BORDER};
    border-radius:4px; padding:3px 6px; min-height:22px; }}
QLineEdit:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color:{ACCENT}; }}
QDoubleSpinBox:disabled, QComboBox:disabled, QLineEdit:disabled {{ color:#4e5f65; border-color:#202c31; }}
QPushButton {{ background:#1f3a37; color:#bff3e8; border:1px solid #35605a; border-radius:5px;
    padding:6px 12px; }}
QPushButton:hover {{ background:#285049; border-color:{ACCENT}; }}
QPushButton:pressed {{ background:#132a28; }}
QPushButton:disabled {{ background:#18242a; color:#4e5f65; border-color:#202c31; }}
QPushButton#run {{ font-size:12pt; font-weight:700; min-width:130px; min-height:34px;
    background:{ACCENT}; color:{BG}; border:none; }}
QPushButton#run:hover {{ background:#5fe0cb; }}
QPushButton#run[running="true"] {{ background:{DANGER}; color:#fff; }}
QPushButton#run[running="true"]:hover {{ background:#ea7378; }}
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
