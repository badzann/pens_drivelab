"""PENS DriveLab D2: aplikasi desktop.

Thread GUI tidak pernah menunggu ack: semua perintah lewat SerialWorker (antrean, STOP
mendahului). Telemetri F dikuras dari antrean Link oleh timer 40 ms (≤25 fps plot).
"""

import csv
import json
import os
import random
import sys
import time
from collections import deque
from pathlib import Path
from queue import Empty

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QDir, QLockFile, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from serial.tools.list_ports import comports

import style
from experiment import MODES, NOT_FOR_OL, Experiment, Recorder, bench_cap
from protocol import Fast
from serial_worker import SerialWorker

ROOT = Path(__file__).resolve().parent.parent
IOFF_DEFAULT, ISENS_DEFAULT = 1640.32, 122.1  # mV dan mV/A, sama dengan bawaan firmware (cal)
ZERO_FRAMES = 50  # 1 s telemetri untuk kalibrasi nol arus
TESTED_UMAX = 150  # CAL UMAX dalam permil (15%)
sys.path.insert(0, str(ROOT / "tools"))
from drivelab_probe import STATES, open_port  # noqa: E402
from timeline import Timeline  # noqa: E402
from replay import CSVLoader, ReplayPage  # noqa: E402

FAULTS = ["—", "COMM", "OVERSPEED", "STALL", "OVERCURRENT", "UNDERVOLT", "OVERVOLT",
          "ENC_SIGN", "REV_TIMEOUT", "OVERRUN"]
OL_NA = "Tidak berlaku untuk OL: OL dikendalikan duty, bukan target RPM."
CHART_TIP = ("Tarik untuk menggeser. Gulir di grafik untuk zoom waktu atau di sumbu kiri "
             "untuk zoom nilai. Klik dua kali untuk kembali otomatis.")
DUTY_TIP = ("Duty = perintah kontroler ke motor, per tick 20 ms. Level pin D3 bisa terbalik: "
            "saat CW pin bernilai 100% − duty. Gelombang pin yang terukur ada di panel PWM.")
PWM_TIP = ("Gelombang pin D3 diukur firmware D2.1 dari tepi naik/turun, rata-rata tiap 100 ms. "
           "Sumbu waktu memakai periode terukur (Due ±1 kHz). \"Ke motor\" memperhitungkan pin DIR: "
           "CW dengan duty > 0 membalik level pin, saat henti pin LOW berarti motor 0%. "
           "\"?\" muncul bila ukuran 100 ms belum cocok dengan duty terbaru, misalnya saat ramp.")
TABLE = [
    ("Mode", None, "Mode kontrol dan nomor ulangan."),
    ("Rise (s)", "rise_s", "Waktu naik dari 10% ke 90% perubahan respons."),
    ("OS (%)", "OS_pct", "Overshoot: puncak di atas nilai akhir, dalam persen perubahan."),
    ("Settling (s)", "settle_s", "Waktu sampai respons tetap di pita ±2% nilai akhir."),
    ("RPM akhir", "rpm_final", "Rerata RPM pada 2 detik terakhir fase step."),
    ("Error (RPM)", "error_rpm", "Target step dikurangi RPM akhir."),
    ("IAE", "IAE", "Integral |error| 0–8 s; error dalam satuan duty (RPM/40)."),
    ("TV duty", "TV_pct", "Total variasi duty 0–8 s: jumlah |perubahan duty| dalam %."),
]


class SignalView(pg.ViewBox):
    """Zoom waktu di bawah kursor. Sumbu kiri tetap mengatur skala nilai."""

    on_reset = None   # klik ganda: bila diisi, dipanggil sebagai ganti enableAutoRange()
    time_bounds = None

    def childrenBounds(self, *args, **kwargs):
        bounds = super().childrenBounds(*args, **kwargs)
        if self.time_bounds is not None:
            # Padding piksel bawaan berbeda untuk dua grafik dengan lebar berbeda.
            bounds[0] = list(self.time_bounds)
        return bounds

    def suggestPadding(self, axis):
        if axis == 0 and self.time_bounds is not None:
            return 0.025
        return super().suggestPadding(axis)

    def wheelEvent(self, ev, axis=None):
        super().wheelEvent(ev, axis=0 if axis is None else axis)

    def mouseClickEvent(self, ev):
        if ev.double() and ev.button() == Qt.LeftButton:
            (self.on_reset or self.enableAutoRange)()
            ev.accept()
        else:
            super().mouseClickEvent(ev)


class Spin(QDoubleSpinBox):
    """Isian angka tanpa seleksi otomatis: saat fokus atau +/− hanya kursor yang berkedip."""

    def stepBy(self, steps):
        super().stepBy(steps)
        self.lineEdit().deselect()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        QTimer.singleShot(0, self.lineEdit().deselect)


class FitScroll(QScrollArea):
    """Area gulir yang tidak tumbuh melebihi isinya (tidak ada celah kosong di layar penuh)."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

    def sizeHint(self):
        hint = self.widget().sizeHint() if self.widget() else super().sizeHint()
        frame = 2 * self.frameWidth()
        return QSize(hint.width() + frame, hint.height() + frame)


def number(low, high, value, digits=0, tip=""):
    field = Spin()
    field.setDecimals(digits)
    field.setRange(low, high)
    field.setValue(value)
    field.setSingleStep(10 ** -min(2, digits))
    field.setToolTip(tip)
    return field


def label(text, name):
    widget = QLabel(text)
    widget.setObjectName(name)
    return widget


def combo(items, tip=""):
    widget = QComboBox()
    widget.addItems(items)
    widget.setToolTip(tip)
    return widget


class Dashboard(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = SerialWorker()
        self.worker.linkUp.connect(self.on_link_up)
        self.worker.linkDown.connect(self.on_link_down)
        self.worker.done.connect(self.on_done)
        self.link = None
        self.connecting = False
        self.calibration = {}
        self.confirmed_umax = TESTED_UMAX
        self.skipped_umax = False
        self.limit_box = None
        self.zero_samples = None
        self.event_index = 0
        self.clock = Timeline()
        self.trace = deque(maxlen=1500)
        self.live_end = None   # waktu sampel terakhir pada gambar sebelumnya
        self.replay = None
        self.csv_loader = CSVLoader()
        self.csv_loader.ready.connect(self.replay_ready)
        self.recorder = Recorder(ROOT / "runs", self.meta)
        self.disconnect_file_error = ""
        self.exp = None
        self.experiment_warning = ""
        self.proposal = None
        self.last_frame = None
        self.last_rx = 0.0
        self.frame_at = 0.0
        self.last_state = None
        self.close_on_idle = False
        self.start_pending = False
        self.stop_pending = False
        self.stop_acked_at = None
        self.pending = {}
        self.busy = set()
        self.serial_no = 0
        self.clear_buttons = []
        self.setWindowTitle("PENS DriveLab")
        self.resize(1280, 720)
        self.setMinimumSize(1000, 600)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 0)
        root.setSpacing(8)
        root.addLayout(self.build_header())
        split = QSplitter()
        split.addWidget(self.build_controls())
        split.addWidget(self.build_tabs())
        split.setStretchFactor(1, 1)
        split.setSizes([340, 920])
        root.addWidget(split, 1)
        self.note = label("Hubungkan Arduino Due atau jatuhkan satu CSV rekaman di sini untuk memutarnya.", "status")
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        root.addWidget(self.note)
        self.mode.currentIndexChanged.connect(self.refresh_enabled)
        self.refresh_enabled()
        self.setAcceptDrops(True)
        # Jangan biarkan kolom port atau isian angka menerima path sebagai teks.
        for edit in self.findChildren(QLineEdit):
            edit.setAcceptDrops(False)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(40)

    # ------------------------------------------------------------ layout
    def build_header(self):
        top = QHBoxLayout()
        top.addWidget(label("PENS DriveLab", "title"))
        self.badge = label("OFFLINE", "badge")
        top.addWidget(self.badge)
        self.state = label("—", "sub")
        top.addWidget(self.state)
        top.addStretch()
        self.set_badge("OFFLINE", None)
        return top

    def build_controls(self):
        body = QWidget()
        box = QVBoxLayout(body)
        box.setContentsMargins(4, 4, 8, 4)
        box.setSpacing(6)
        self.rpm = label("—", "rpm")
        box.addWidget(self.rpm)
        self.power = label("Duty — · V — · I —", "sub")
        self.power.setToolTip(DUTY_TIP)
        box.addWidget(self.power)

        self.mode = combo(MODES, "OL: duty manual. P/PI/PD/PID: loop tertutup ke setpoint RPM.")
        self.direction = combo(["Forward / CW", "Reverse / CCW"],
                               "Arah putar. Saat berjalan, ganti arah memicu ramp turun dulu.")
        self.sp = number(0, 3500, 450, tip="Target kecepatan untuk mode loop tertutup.")
        self.pwm = number(0, 100, 10, 1, "Duty tetap untuk mode OL.")
        self.group(box, "Gerak", [("Mode", self.mode), ("Arah", self.direction),
                                  ("Setpoint (RPM)", self.sp), ("PWM manual (%)", self.pwm)])

        self.limit = number(0, 100, TESTED_UMAX / 10, 1,
                            "Duty maksimum untuk semua mode. Batas teruji 15%; naikkan hanya dengan data arus motor.")
        self.group(box, "Batas", [("Batas duty (%)", self.limit)])

        tips = ("Penguatan proporsional terhadap error (satuan duty per RPM/40).",
                "Penguatan integral: menghapus error tetap. Satuan 1/s.",
                "Penguatan derivatif pada PV, meredam lonjakan. Satuan s.")
        self.gains = [number(0, hi, d, 4, tip) for hi, d, tip in zip((10, 100, 5), (0.5, 0, 0), tips)]
        self.tf = number(20, 500, 60, tip="Konstanta filter derivatif. Lebih besar = lebih halus.")
        self.aw = combo(["ON", "OFF"], "Anti-windup: integral berhenti bertambah saat duty jenuh.")
        self.group(box, "Kontroler", [("Kp", self.gains[0]), ("Ki (1/s)", self.gains[1]),
                                      ("Kd (s)", self.gains[2]), ("Filter D (ms)", self.tf),
                                      ("Anti-windup", self.aw)])

        scroll = FitScroll()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        # Tombol aksi langsung di bawah isian dan di luar area gulir: di layar penuh tidak ada
        # celah di tengah, di layar 768 px isian yang menggulir, tombol tetap terlihat.
        column = QWidget()
        outer = QVBoxLayout(column)
        outer.setContentsMargins(0, 0, 0, 4)
        outer.setSpacing(6)
        outer.addWidget(scroll)
        connection = QHBoxLayout()
        outer.addLayout(connection)
        self.port = QComboBox()
        self.port.setEditable(True)
        self.port.lineEdit().setPlaceholderText("Tidak ada port")
        self.port.setToolTip("Port Programming Arduino Due (115200 baud). "
                             "Daftar diperbarui otomatis saat USB dicolok atau dicabut.")
        self.refresh_ports()
        self.port_timer = QTimer(self)
        self.port_timer.timeout.connect(self.refresh_ports)
        self.port_timer.start(1000)
        connection.addWidget(self.port, 1)
        self.connbtn = self.button(connection, "Hubungkan", self.connect_port)
        self.connbtn.setMinimumWidth(110)
        self.runbtn = self.button(outer, "START", self.toggle_run)
        self.runbtn.setObjectName("run")
        self.runbtn.setProperty("running", False)
        self.runbtn.setToolTip("START mengirim parameter lalu menyalakan motor. STOP selalu aktif.")
        self.applybtn = self.button(outer, "Terapkan kontrol", self.apply)
        self.applybtn.setToolTip("Kirim mode, arah, setpoint, gain, dan batas ke firmware.")
        row = QHBoxLayout()
        outer.addLayout(row)
        self.clearbtn = self.button(row, "Clear fault", self.clear_fault)
        self.clearbtn.setToolTip("Hapus fault. Hanya diterima saat motor berhenti dan penyebabnya hilang.")
        self.recbtn = self.button(row, "Rekam CSV", self.toggle_record)
        self.recbtn.setToolTip("Rekam telemetri ke folder runs (CSV + JSON).")
        self.zerobtn = self.button(outer, "Kalibrasi Arus", self.calibrate_current)
        self.zerobtn.setToolTip("Saat IDLE dan poros diam: ukur arus 1 s, geser IOFF supaya arus terbaca 0, "
                                "kirim CAL IOFF, lalu simpan ke calibration.json.")
        outer.addStretch(1)
        column.setMinimumWidth(320)
        return column

    def group(self, parent, title, rows):
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setVerticalSpacing(3)
        form.setContentsMargins(8, 4, 8, 4)
        for name, field in rows:
            form.addRow(name, field)
        parent.addWidget(box)
        return box

    def chart(self, title, clear=None, clear_tip=""):
        c = pg.PlotWidget(background=style.PLOT_BG, viewBox=SignalView())
        # Petunjuk di sumbu saja, supaya tooltip tidak menutupi kurva saat kursor diam di grafik.
        for side in ("left", "bottom"):
            c.getAxis(side).setToolTip(CHART_TIP)
        c.setLabel("left", title)
        c.setLabel("bottom", "Waktu MCU (s)")
        c.showGrid(x=True, y=True, alpha=0.15)
        c.setClipToView(True)
        c.setDownsampling(auto=True, mode="peak")
        c.addLegend(offset=(10, 5))
        if clear:
            self.add_clear_button(c, clear, clear_tip)
        return c

    def add_clear_button(self, chart, callback, tip):
        """Tombol hapus kecil di pojok kiri bawah grafik, di sebelah tombol "A" pyqtgraph.

        Seperti tombol "A", hanya muncul saat kursor berada di atas grafik.
        """
        item = chart.getPlotItem()
        icon = QIcon(str(Path(style.ICONS) / "clear.svg")).pixmap(28, 28)
        btn = pg.ButtonItem(pixmap=icon, width=14, parentItem=item)
        btn.setToolTip(tip)
        btn.clicked.connect(lambda _: callback())
        btn.hide()

        def place():
            btn.setPos(18, item.size().height() - 14)

        original = item.updateButtons

        def update_buttons():
            original()
            btn.setVisible(item.mouseHovering)

        item.updateButtons = update_buttons
        item.geometryChanged.connect(place)
        place()
        self.clear_buttons.append(btn)
        return btn

    def build_tabs(self):
        tabs = QTabWidget()
        live = QWidget()
        graphs = QVBoxLayout(live)
        bottom = QHBoxLayout()
        self.lines = []
        charts = []
        for title, signals in [("Kecepatan (RPM)", [("PV", style.ACCENT), ("Setpoint", style.WARN)]),
                               ("Duty (%)", [("Duty", "#8eb3f8")])]:
            chart = self.chart(title, self.clear_live_plot,
                               "Bersihkan sinyal live. Telemetri dan rekaman CSV tidak terpengaruh.")
            if title.startswith("Duty"):
                chart.getAxis("left").setToolTip(DUTY_TIP + "\n" + CHART_TIP)
            charts.append(chart)
            for name, color in signals:
                self.lines.append(chart.plot(name=name, pen=pg.mkPen(color, width=2)))
        self.speed_chart, self.duty_chart = charts
        # Rentang waktu kedua grafik selalu sama: geser/zoom satu, yang lain ikut. Nilai waktunya
        # disalin, bukan setXLink, karena setXLink menyejajarkan posisi layar dan Duty hanya selebar
        # separuh grafik kecepatan.
        self.bind_time(self.speed_chart, self.duty_chart, self.follow_live)
        # Kotak kanan bawah: gelombang PWM pin D3 dari frame W (periode dan high terukur).
        pwm_view = SignalView(defaultPadding=0)
        pwm_view.setMouseEnabled(x=True, y=False)
        pwm_view.setLimits(yMin=-0.12, yMax=1.12, minYRange=1.24)
        pwm_view.setRange(xRange=(0, 3), yRange=(-0.12, 1.12), padding=0, disableAutoRange=False)
        self.pwm_chart = pg.PlotWidget(background=style.PLOT_BG, viewBox=pwm_view)
        self.pwm_chart.setLabel("left", "PWM")
        self.pwm_chart.setLabel("bottom", "Waktu (ms)")
        self.pwm_chart.showGrid(x=True, y=True, alpha=0.15)
        self.pwm_chart.getAxis("left").setTicks([[(0, "LOW"), (1, "HIGH")]])
        self.pwm_curve = self.pwm_chart.plot(pen=pg.mkPen("#8eb3f8", width=2))
        self.pwm_text = ""
        self.pwm_shown = None
        self.show_pwm(None)
        graphs.addWidget(self.speed_chart, 3)
        graphs.addLayout(bottom, 2)
        bottom.addWidget(self.duty_chart, 1)
        bottom.addWidget(self.pwm_chart, 1)
        tabs.addTab(live, "Live")

        exp = QWidget()
        layout = QVBoxLayout(exp)
        layout.setSpacing(6)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(5)
        layout.addLayout(grid)
        self.base = number(0, 3499, 200, tip="Setpoint awal benchmark (fase 1, 6 s).")
        self.step = number(1, 3500, 450, tip="Setpoint step benchmark (fase 2, 12 s). Harus ≤ batas duty × 40 RPM.")
        self.ub = number(0, 99, 5, 1, "Duty awal untuk Step ID dan benchmark OL.")
        self.us = number(0.1, 100, 15, 1, "Duty step untuk Step ID dan benchmark OL.")
        self.points = QLineEdit()
        self.points.setPlaceholderText("Contoh 8, 12 · isi setelah uji statis")
        self.points.setToolTip("Titik operasi tambahan untuk Step ID, duty awal dalam %, dipisah koma.")
        self.hold = number(3, 60, 6, tip="Lama tiap fase Step ID. Minimal 5 × konstanta waktu motor.")
        self.target = combo(["PI", "PID"], "Kontroler yang dihitung gain-nya oleh SIMC.")
        self.preset = combo(["Agresif", "Seimbang", "Konservatif"],
                            "Preset τc (respons loop tertutup yang diminta): τc = 1, 2, atau 4 × θe.")
        self.preset.setCurrentIndex(1)
        rows = [("Benchmark baseline / step (RPM)", (self.base, self.step)),
                ("OL atau ID baseline / step (%)", (self.ub, self.us)),
                ("Baseline ID tambahan (%)", (self.points,)),
                ("Durasi tiap fase ID (s)", (self.hold,)),
                ("Auto-tune untuk", (self.target, self.preset))]
        for r, (name, fields) in enumerate(rows):
            grid.addWidget(QLabel(name), r, 0)
            for c, w in enumerate(fields):
                grid.addWidget(w, r, 1 + c, 1, 2 if len(fields) == 1 else 1)
        self.quant = QCheckBox("Prediksi dengan kuantisasi PWM dan encoder")
        self.quant.setToolTip("Prediksi SIMC memperhitungkan resolusi PWM 8 bit dan encoder 3,75 RPM.")
        grid.addWidget(self.quant, len(rows), 0, 1, 3)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.benchbtn = self.button(buttons, "Benchmark 3×", lambda: self.experiment("BENCH"))
        self.benchbtn.setToolTip("Tiga ulangan step setpoint pada mode terpilih.")
        self.suitebtn = self.button(buttons, "5 mode × 3", self.suite)
        self.suitebtn.setToolTip("Benchmark kelima mode dalam urutan acak, gain sama dari panel.")
        self.idbtn = self.button(buttons, "Step ID + SIMC 3×", lambda: self.experiment("ID"))
        self.idbtn.setToolTip("Step duty open-loop, fit model FOPDT, lalu hitung usulan gain SIMC.")
        self.acceptbtn = self.button(buttons, "Terapkan usulan", self.accept)
        self.acceptbtn.setToolTip("Kirim gain usulan SIMC ke firmware setelah konfirmasi. Tidak menyalakan motor.")
        self.compare = self.chart("Respons step (RPM)", self.clear_experiment_plot,
                                  "Bersihkan kurva respons. Tabel dan teks hasil tetap.")
        results = QSplitter(Qt.Vertical)
        results.addWidget(self.compare)
        layout.addWidget(results, 1)
        self.table = QTableWidget(0, len(TABLE))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for i, (title, _, tip) in enumerate(TABLE):
            item = QTableWidgetItem(title)
            item.setToolTip(tip)
            self.table.setHorizontalHeaderItem(i, item)
        results.addWidget(self.table)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("Ringkasan hasil eksperimen muncul di sini.")
        results.addWidget(self.result)
        results.setStretchFactor(0, 3)
        results.setStretchFactor(1, 2)
        results.setStretchFactor(2, 1)
        tabs.addTab(exp, "Eksperimen")
        self.tabs = tabs
        return tabs

    @staticmethod
    def bind_time(first, second, reset):
        for src, dst in ((first, second), (second, first)):
            view = src.getViewBox()
            view.on_reset = reset
            view.sigRangeChangedManually.connect(
                lambda mask, s=view, d=dst.getViewBox(): mask[0] and d.setXRange(*s.viewRange()[0], padding=0))
            src.getPlotItem().autoBtn.clicked.connect(lambda *_: reset())

    @staticmethod
    def dropped_csv(event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile() and event.possibleActions() & Qt.CopyAction:
            path = Path(urls[0].toLocalFile())
            if path.suffix.lower() == ".csv":
                return path

    def dragEnterEvent(self, event):
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if self.dropped_csv(event) and not (self.link or self.connecting):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        self.dragMoveEvent(event)
        if not event.isAccepted():
            return
        if self.replay:
            self.replay.pause()
        self.notify("Membaca rekaman CSV…")
        self.csv_loader.load(self.dropped_csv(event))

    @Slot(int, object, object)
    def replay_ready(self, request, path, result):
        if request != self.csv_loader.request or self.link or self.connecting:
            return
        if isinstance(result, str):
            self.notify(f"CSV tidak dapat diputar. {result}", "error")
            return
        if self.replay is None:
            self.replay = ReplayPage(self.chart)
            self.bind_time(self.replay.speed, self.replay.signal, self.replay.reset_view)
            self.tabs.addTab(self.replay, "Replay")
        self.tabs.setCurrentWidget(self.replay)
        self.replay.start(path, result)
        self.notify("Replay offline. Jatuhkan CSV lain untuk mengganti rekaman.", "ok")

    def close_replay(self):
        self.csv_loader.cancel()
        if self.replay:
            self.replay.pause()
            self.tabs.removeTab(self.tabs.indexOf(self.replay))
            self.replay.deleteLater()
            self.replay = None

    def button(self, layout, title, callback):
        # Efek klik ada di QSS (:pressed menekan tombol ke bawah), tanpa animasi kedip.
        b = QPushButton(title)
        layout.addWidget(b)

        def invoke():
            try:
                callback()
            except Exception as exc:
                self.notify(str(exc), "error")

        b.clicked.connect(invoke)
        return b

    def show_pwm(self, wave, dr=0, u10=0):
        """Gambar 3 periode gelombang pin D3 dengan sumbu waktu nyata (ms).

        Level pin dibalik hanya saat DIR HIGH, yaitu CW dengan duty > 0 (mapDrive).
        Saat henti DIR LOW dan PWM 0. "Ke motor" dihitung dari pin terukur dan
        keadaan DIR menurut frame F terbaru. Bila tidak cocok dengan duty F
        (W dirata-rata 100 ms, misalnya saat ramp), tampilkan "?". Selisih dihitung
        dengan bilangan bulat supaya tepat 2 poin tidak ikut "?". Bila duty 8 bit sudah 0
        tetapi pin masih aktif, W itu dari sebelum berhenti, jadi juga "?".
        """
        key = (wave, dr, u10)
        if key == self.pwm_shown:
            return
        self.pwm_shown = key
        if wave is None:
            self.pwm_curve.setData([], [])
            text = "Belum ada data PWM.\nPerlu firmware D2.1 dan koneksi aktif."
        else:
            n, period, high, level, _ = wave
            a, b = (high, period) if n else (level, 1)      # fraksi pin HIGH = a/b
            pin = 100 * a / b
            duty8 = (u10 * 255 + 500) // 1000
            if dr == 0 and duty8 > 0:                       # DIR HIGH: level pin terbalik
                a = b - a
            motor = 100 * a / b
            shown = f"{motor:.1f}%" if n else f"{motor:.0f}%"
            if abs(1000 * a - u10 * b) > 20 * b or (duty8 == 0 and a):
                shown = "? (berubah, tunggu stabil)"
            if n:
                t, h = period / 1000, high / 1000
                x = [v for k in range(3) for v in (k * t, k * t + h, k * t + h, (k + 1) * t)]
                y = [1, 1, 0, 0] * 3
                text = (f"f {1e6 / period:.0f} Hz · T {t:.3f} ms · high {h:.3f} ms\n"
                        f"duty pin {pin:.1f}% · ke motor {shown}")
            else:
                x, y = [0, 3], [level, level]
                text = (f"PWM diam: pin {'HIGH' if level else 'LOW'} terus\n"
                        f"duty pin {pin:.0f}% · ke motor {shown}")
            self.pwm_curve.setData(x, y)
        self.pwm_text = text
        self.pwm_chart.setToolTip(text + "\n\n" + PWM_TIP)

    def clear_live_plot(self):
        self.trace.clear()
        self.live_end = None
        for chart in (self.speed_chart, self.duty_chart):
            chart.getViewBox().time_bounds = None
        for line in self.lines:
            line.setData([], [])
        self.follow_live()

    def follow_live(self, axis=None):
        """Grafik kecepatan dan duty kembali mengikuti data (axis None = X dan Y)."""
        for chart in (self.speed_chart, self.duty_chart):
            chart.getViewBox().enableAutoRange(axis)

    def clear_experiment_plot(self):
        self.compare.clear()
        self.compare.enableAutoRange()

    # ------------------------------------------------------------ umpan balik
    def notify(self, text, level="info"):
        self.note.setText(text)
        self.note.setProperty("level", level)
        self.note.style().unpolish(self.note)
        self.note.style().polish(self.note)

    def set_badge(self, text, st):
        bg, fg, border = style.BADGE[st]
        self.badge.setText(text)
        self.badge.setStyleSheet(f"background:{bg};color:{fg};border:1px solid {border};")

    def set_busy(self, button, busy):
        if busy:
            self.busy.add(button)
            button.setProperty("idle_text", button.text())
            button.setText(button.text() + " …")
        elif button in self.busy:
            self.busy.discard(button)
            button.setText(button.property("idle_text"))
        self.refresh_enabled()

    def set_running(self, running):
        if bool(self.runbtn.property("running")) == running:
            return
        self.runbtn.setText("STOP" if running else "START")
        self.runbtn.setProperty("running", running)
        self.runbtn.style().unpolish(self.runbtn)
        self.runbtn.style().polish(self.runbtn)

    def refresh_enabled(self):
        connected = self.link is not None
        locked = self.exp is not None or self.start_pending or self.stop_pending
        m = self.mode.currentIndex()
        rules = [(self.sp, m != 0), (self.pwm, m == 0), (self.gains[0], m != 0),
                 (self.gains[1], m in (2, 4)), (self.gains[2], m in (3, 4)),
                 (self.tf, m in (3, 4)), (self.aw, m in (2, 4))]
        for widget, applies in rules:
            widget.setEnabled(applies and not locked)
        for widget in (self.mode, self.direction, self.limit, self.base, self.step, self.ub,
                       self.us, self.points, self.hold, self.target, self.preset):
            widget.setEnabled(not locked)
        for b, ok in ((self.applybtn, connected and not locked), (self.clearbtn, connected),
                      (self.recbtn, connected and not locked), (self.benchbtn, connected and not locked),
                      (self.suitebtn, connected and not locked), (self.idbtn, connected and not locked),
                      (self.acceptbtn, connected and not locked and self.proposal is not None),
                      (self.zerobtn, connected and not locked),
                      (self.connbtn, True), (self.runbtn, connected)):
            b.setEnabled(ok and b not in self.busy)
        if self.connbtn not in self.busy:
            self.connbtn.setText("Putuskan" if connected else "Hubungkan")
        self.recbtn.setText("● Selesai merekam" if self.recorder.active and not locked else "Rekam CSV")
        self.port.setEnabled(not connected and not self.connecting)

    # ------------------------------------------------------------ perintah
    def require_link(self):
        if not self.link:
            raise ValueError("Hubungkan Arduino Due.")

    def send(self, name, commands, button=None, on_ok=None, on_fail=None):
        self.serial_no += 1
        tag = f"{name}#{self.serial_no}"
        self.pending[tag] = (button, on_ok, on_fail)
        if button:
            self.set_busy(button, True)
        self.worker.submit(tag, commands)
        return tag

    def on_done(self, tag, ok, message, failure):
        # ACK lama sudah bisa mengantre di Qt sebelum poll berikutnya.
        if self.link and self.link.local_stop_index:
            self.check_events(self.link)
        button, on_ok, on_fail = self.pending.pop(tag, (None, None, None))
        if button:
            self.set_busy(button, False)
        if ok:
            if on_ok:
                on_ok()
        elif on_fail:
            on_fail(message, failure)
        else:
            self.notify(message, "error")

    def refresh_ports(self):
        """Ikuti port yang dicolok/dicabut. Arduino (VID 0x2341) di atas. Diam saat terhubung."""
        if self.link or self.connecting or self.port.view().isVisible():
            return
        found = sorted(comports(), key=lambda p: (p.vid != 0x2341, len(p.device), p.device))
        names = [p.device for p in found]
        old = [self.port.itemText(i) for i in range(self.port.count())]
        if names == old:
            return
        current = self.port.currentText().strip()
        added = [n for n in names if n not in old]
        if current and current not in old:
            choice = current                    # diketik manual, jangan ditimpa
        elif added:
            choice = added[0]                   # perangkat yang baru dicolok
        else:
            choice = current if current in names else (names[0] if names else "")
        self.port.blockSignals(True)
        self.port.clear()
        for p in found:
            self.port.addItem(p.device)
            self.port.setItemData(self.port.count() - 1, p.description, Qt.ToolTipRole)
        self.port.setCurrentText(choice)
        self.port.blockSignals(False)

    def connect_port(self):
        if self.link or self.connecting:
            self.disconnect()
            return
        port = self.port.currentText().strip()
        if not port or port.startswith("exec:"):
            raise ValueError("Pilih port serial fisik.")
        self.attach(lambda: open_port(port))

    def attach(self, opener):
        calfile = ROOT / "calibration.json"
        try:
            calibration = json.loads(calfile.read_text()) if calfile.exists() else {}
            self.skipped_umax = float(calibration.get("UMAX", 0)) > TESTED_UMAX
        except (TypeError, ValueError) as exc:
            raise ValueError(f"calibration.json tidak valid: {exc}")
        if self.skipped_umax:
            # Saat koneksi awal belum ada telemetri IDLE untuk konfirmasi.
            del calibration["UMAX"]
        self.close_replay()
        self.connecting = True
        self.set_busy(self.connbtn, True)
        self.notify("Menghubungkan… Due reset saat port dibuka, tunggu beberapa detik.")
        self.worker.open(opener, calibration)

    def on_link_up(self, info):
        self.connecting = False
        self.set_busy(self.connbtn, False)
        self.link = self.worker.link
        self.event_index = len(self.link.events)
        if self.link.local_stop_index:
            self.event_index = self.link.local_stop_index - 1
        self.confirmed_umax = TESTED_UMAX
        self.calibration = info["calibration"]
        status = info["status"]
        for field, key in zip(self.gains, ("kp", "ki", "kd")):
            field.setValue(float(status[key]))
        self.mode.setCurrentIndex(int(status["md"]))
        self.direction.setCurrentIndex(int(status["dr"]))
        self.tf.setValue(float(status["tf_ms"]))
        self.aw.setCurrentIndex(0 if int(status["aw"]) else 1)
        # Buang frame yang masuk selama connect: membuka port me-reset Due, jadi antrean bisa
        # berisi F dari sesi sebelum reset (perilaku versi lama, bd525c3).
        while not self.link.fq.empty():
            self.link.fq.get_nowait()
        self.clock = Timeline()
        self.clear_live_plot()
        self.pwm_chart.enableAutoRange()
        self.last_frame = None
        self.last_state = None
        self.last_rx = time.monotonic()
        self.refresh_enabled()
        if self.skipped_umax:
            self.notify("Terhubung. UMAX di atas 15% dari calibration.json dilewati. "
                        "Atur Batas duty lewat panel saat IDLE.", "warn")
        else:
            self.notify("Terhubung. Siap menerima telemetri.", "ok")

    def disconnect(self, reason=""):
        self.close_limit_box()
        self.exp = None
        self.proposal = None
        self.link = None
        self.start_pending = False
        self.stop_pending = False
        self.close_on_idle = False
        self.worker.close(reason)
        self.disconnect_file_error = self.close_recording("disconnected", reason or "Koneksi ditutup.")
        self.refresh_enabled()

    def on_link_down(self, reason):
        if self.connecting:
            self.set_busy(self.connbtn, False)
        self.connecting = False
        self.link = None
        self.close_limit_box()
        if self.zero_samples is not None:
            self.zero_samples = None
            self.set_busy(self.zerobtn, False)
        self.exp = None
        self.proposal = None
        self.start_pending = False
        self.stop_pending = False
        self.close_on_idle = False
        file_error = self.disconnect_file_error or self.close_recording(
            "disconnected", reason or "Koneksi ditutup.")
        self.disconnect_file_error = ""
        if file_error:
            reason = f"{reason or 'Koneksi ditutup.'} {file_error}"
        self.last_frame = None
        self.last_state = None
        self.clear_live_plot()
        self.rpm.setText("—")
        self.show_pwm(None)
        self.power.setText("Duty — · V — · I —")
        self.state.setText("—")
        self.set_badge("OFFLINE", None)
        self.set_running(False)
        self.refresh_enabled()
        self.notify(reason or "Koneksi ditutup.", "error" if reason else "info")

    def idle(self):
        if self.start_pending or self.stop_pending:
            raise ValueError("Tunggu konfirmasi status motor.")
        f = self.last_frame
        if not f or f.st != 0 or abs(f.rpm10) >= 300:
            raise ValueError("Tunggu IDLE dan poros berhenti.")
        if self.exp:
            raise ValueError("Eksperimen sedang berjalan.")

    @staticmethod
    def limit_question(umax):
        return (f"Batas duty {umax / 10:g}% melebihi batas teruji 15%.\n"
                "Arus motor belum diukur. Motor bisa melampaui ambang OVERSPEED "
                "(bawaan 4025 RPM).\n\nLanjutkan?")

    def confirm_limit(self, umax):
        if umax <= self.confirmed_umax:
            return True
        link = self.link
        epoch = link.epoch
        serial_no = self.serial_no
        answer = QMessageBox.question(
            self, "Konfirmasi batas duty", self.limit_question(umax),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        # Qt tetap memproses telemetri dan putus koneksi selama dialog terbuka.
        if (self.link is not link or link.epoch != epoch or not link.alive
                or link.local_stop_index or self.serial_no != serial_no):
            return False
        if answer != QMessageBox.Yes:
            self.notify("Dibatalkan. Batas duty dan perintah tidak dikirim.", "warn")
            return False
        self.idle()
        self.confirmed_umax = umax
        return True

    def ask_limit_running(self, umax):
        """Konfirmasi saat motor berputar: dialog non-modal agar STOP tetap bisa ditekan."""
        if self.limit_box is not None:
            self.limit_box.raise_()
            self.limit_box.activateWindow()
            return
        link, epoch = self.link, self.link.epoch
        box = QMessageBox(QMessageBox.Question, "Konfirmasi batas duty", self.limit_question(umax),
                          QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.No)
        box.setWindowModality(Qt.NonModal)
        box.setAttribute(Qt.WA_DeleteOnClose)

        def answered(button):
            if self.limit_box is not box:
                return                      # sudah dibatalkan oleh STOP atau putus koneksi
            self.limit_box = None
            if self.link is not link or link.epoch != epoch or not link.alive or link.local_stop_index:
                return
            if box.standardButton(button) != QMessageBox.Yes:
                self.notify("Dibatalkan. Batas duty dan perintah tidak dikirim.", "warn")
                return
            self.confirmed_umax = umax
            try:
                self.apply()
            except Exception as exc:
                self.notify(str(exc), "error")

        box.buttonClicked.connect(answered)
        self.limit_box = box
        box.show()
        self.notify("Konfirmasi batas duty di jendela dialog. Motor tetap berjalan, STOP tetap aktif.", "warn")

    def close_limit_box(self):
        box, self.limit_box = self.limit_box, None
        if box is not None:
            box.close()

    def control_commands(self):
        if self.exp:
            raise ValueError("Parameter terkunci selama eksperimen.")
        idle = self.last_frame is not None and self.last_frame.st == 0
        mode = self.mode.currentIndex()
        if not mode and self.pwm.value() > self.limit.value():
            raise ValueError("PWM melebihi batas duty.")
        umax = round(self.limit.value() * 10)
        if idle and not self.confirm_limit(umax):
            return None
        if not idle and umax > self.confirmed_umax:
            self.ask_limit_running(umax)
            return None
        # D2.1 menerima CAL UMAX saat IDLE dan RUNNING. Batas selalu dikirim lebih dulu.
        cmds = [("CAL", "UMAX", umax)]
        cmds += [("GAINS", *[f"{g.value():.4f}" for g in self.gains]),
                 ("TF", int(self.tf.value())), ("AW", int(self.aw.currentIndex() == 0)),
                 ("SP", int(self.sp.value())), ("MODE", mode), ("DIR", self.direction.currentIndex())]
        if not mode:
            cmds.append(("PWM", round(self.pwm.value() * 10)))
        return cmds

    def apply(self):
        self.require_link()
        cmds = self.control_commands()
        if cmds is None:
            return
        mode = self.mode.currentIndex()
        target = f"PWM {self.pwm.value():g}%" if not mode else f"SP {int(self.sp.value())} RPM"
        summary = (f"{MODES[mode]} · {('CW', 'CCW')[self.direction.currentIndex()]} · {target}"
                   f" · batas {self.limit.value():g}%")

        def rejected(message, failure):
            if failure == ("rejected", "CAL"):
                message += (". Batas duty tidak diterima saat ini, tidak ada perintah lain yang dikirim. "
                            "Firmware D2.0 hanya menerimanya saat IDLE: upload D2.1, atau STOP lalu Terapkan.")
            self.notify(message, "error")

        # Jam membuat tiap penerapan terlihat baru, walau parameternya sama.
        self.send("apply", cmds, self.applybtn, lambda: self.notify(
            f"Kontrol diterapkan {time.strftime('%H:%M:%S')}: {summary}.", "ok"), rejected)
        self.notify("Mengirim parameter kontrol…")

    def toggle_run(self):
        f = self.last_frame
        if self.exp or self.start_pending or self.stop_pending or (f is not None and f.st in (1, 2, 3)):
            self.stop()
        else:
            self.start()

    def start(self):
        self.require_link()
        self.idle()
        cmds = self.control_commands()
        if cmds is None:
            return
        cmds.append(("START",))
        self.start_pending = True
        self.set_running(True)
        self.refresh_enabled()
        link = self.link

        def finished(message=None, failure=None):
            if self.link is not link or self.stop_pending:
                return
            if message is not None:
                # Jika ACK START hilang, motor mungkin sudah bergerak. Tetap tawarkan STOP.
                if failure != ("timeout", "START"):
                    self.start_pending = False
                    self.refresh_enabled()
                self.notify(message, "error")
            else:
                self.notify("START diterima. Pantau status motor.", "ok")

        self.send("start", cmds, None, finished, finished)
        self.notify("Mengirim parameter dan START…")

    def stop(self):
        self.require_link()
        self.close_limit_box()
        if self.stop_pending and any(tag.startswith("stop#") for tag in self.pending):
            return
        if self.exp is not None:
            self.close_on_idle = True
        self.exp = None
        self.start_pending = False
        self.request_stop("STOP")
        self.notify("STOP dikirim…", "warn")
        self.refresh_enabled()

    def request_stop(self, verb, *, local=False):
        self.stop_pending = True
        self.stop_acked_at = None
        self.set_running(True)
        self.serial_no += 1
        tag = f"{verb.lower()}#{self.serial_no}"

        def acknowledged():
            self.stop_acked_at = time.monotonic()
            if verb == "STOP" and not local:
                self.notify("STOP diterima. Pantau IDLE dan RPM.", "ok")

        self.pending[tag] = (None, acknowledged, None)
        self.worker.stop(tag, verb)

    def abort_job(self, message):
        self.exp = None
        self.proposal = None
        if self.link:
            self.request_stop("ABORT")
        error = self.close_recording("abort", message)
        self.notify(f"{message} {error}".strip(), "error")
        self.refresh_enabled()

    # ------------------------------------------------------------ kalibrasi arus
    def calibrate_current(self):
        self.require_link()
        self.idle()
        if self.last_frame.u10:
            raise ValueError("Tunggu duty nol.")
        self.zero_samples = []
        self.set_busy(self.zerobtn, True)
        self.notify("Mengukur arus nol selama 1 s. Jangan jalankan motor.")

    def zero_frame(self, r):
        if r.st != 0 or r.u10 or abs(r.rpm10) >= 300:
            self.finish_zero("Kalibrasi Arus dibatalkan karena motor bergerak. Tunggu IDLE lalu ulangi.")
            return
        self.zero_samples.append(r.i_mA)
        if len(self.zero_samples) < ZERO_FRAMES:
            return
        offset = sum(self.zero_samples) / len(self.zero_samples)
        self.zero_samples = None
        try:
            ioff = float(self.calibration.get("IOFF", IOFF_DEFAULT))
            isens = float(self.calibration.get("ISENS", ISENS_DEFAULT))
        except (TypeError, ValueError):
            self.finish_zero("IOFF atau ISENS di calibration.json bukan angka.")
            return
        ioff = round(ioff + offset * isens / 1000, 2)
        if not 0 <= ioff <= 3300:
            self.finish_zero(f"IOFF hasil hitung {ioff:.2f} mV di luar 0..3300. Periksa kabel sensor arus.")
            return

        def saved():
            self.calibration["IOFF"] = ioff
            calfile = ROOT / "calibration.json"
            try:
                data = json.loads(calfile.read_text()) if calfile.exists() else {}
                data["IOFF"] = ioff
                calfile.write_text(json.dumps(data))
            except (OSError, ValueError) as exc:
                self.notify(f"IOFF {ioff:.2f} mV aktif di firmware, tetapi gagal disimpan: {exc}", "error")
                return
            self.notify(f"Nol arus: IOFF {ioff:.2f} mV (offset {offset:+.0f} mA dihapus). "
                        "Disimpan di calibration.json dan dikirim ulang setiap terhubung.", "ok")

        self.set_busy(self.zerobtn, False)      # send() memasang status sibuk sendiri
        self.send("zero", [("CAL", "IOFF", f"{ioff:.2f}")], self.zerobtn, saved)

    def finish_zero(self, message):
        self.zero_samples = None
        self.set_busy(self.zerobtn, False)
        self.notify(message, "error")

    def clear_fault(self):
        self.require_link()
        self.send("clear", [("CLEAR",)], self.clearbtn, lambda: self.notify("Fault dibersihkan.", "ok"))

    # ------------------------------------------------------------ rekaman
    @property
    def output(self):
        return self.recorder.folder

    @output.setter
    def output(self, folder):
        self.recorder.folder = folder

    @property
    def path(self):
        return self.recorder.path

    @property
    def job(self):
        return self.exp

    def meta(self):
        link = self.link
        return dict(
            source="fixture" if link and hasattr(link.port, "p") else "hardware",
            firmware=link.ident if link else None,
            status=dict(link.status) if link else {},
            calibration=self.calibration,
            session=self.clock.session,
        )

    def close_recording(self, reason, message=""):
        self.close_on_idle = False
        try:
            return self.recorder.close(reason, message)
        except (OSError, csv.Error, ValueError) as exc:
            return f"Gagal menutup CSV: {exc}"

    def toggle_record(self):
        if self.exp:
            raise ValueError("Eksperimen merekam otomatis.")
        if self.recorder.active:
            error = self.close_recording("manual_stop")
            self.notify(error or f"Rekaman disimpan: runs/{self.recorder.path.name}",
                        "error" if error else "ok")
        else:
            self.require_link()
            self.recorder.open("manual")
            self.notify(f"Merekam ke runs/{self.recorder.path.name}", "ok")
        self.refresh_enabled()

    # ------------------------------------------------------------ eksperimen
    def suite(self):
        modes = list(range(5))
        random.shuffle(modes)
        self.experiment("BENCH", modes)

    def experiment(self, kind, modes=None):
        self.require_link()
        self.idle()
        if self.recorder.active:
            raise ValueError("Selesaikan rekaman manual dahulu.")
        mode = 0 if kind == "ID" else (modes[0] if modes else self.mode.currentIndex())
        ub, us, limit = self.ub.value(), self.us.value(), self.limit.value()
        bases = [ub]
        if kind == "ID" and self.points.text().strip():
            try:
                extra = [float(x.strip()) for x in self.points.text().split(",")]
            except ValueError:
                raise ValueError("Baseline ID tambahan harus angka dipisah koma, misalnya 8, 12.")
            bases += list(dict.fromkeys(x for x in extra if x != ub))
        if any(not (0 <= x < x + us - ub <= limit) for x in bases) and (kind == "ID" or modes):
            raise ValueError("Rentang PWM melewati batas duty")
        if not mode and not (ub < us <= limit):
            raise ValueError("Periksa baseline, step PWM, dan batas duty.")
        base, step = int(self.base.value()), int(self.step.value())
        if step <= base:
            raise ValueError("RPM step harus lebih tinggi dari baseline.")
        warnings = []
        selected = modes or [mode]
        if kind == "BENCH" and any(selected):
            cap = bench_cap(limit)
            if step > cap:
                raise ValueError(f"Target step {step} RPM melebihi perkiraan maksimum {cap:.0f} RPM "
                                 f"(batas duty {limit:g}% × 40 RPM/%). Turunkan target.")
            if step > 0.9 * cap:
                warnings.append(f"Target {step} RPM dekat batas {cap:.0f} RPM. Kontroler bisa jenuh.")
            # Suite memakai gain yang sama, terlepas dari urutan acak mode.
            for gain, name, action, modes_used in (
                (self.gains[1], "Ki", "integral", (2, 4)),
                (self.gains[2], "Kd", "derivatif", (3, 4)),
            ):
                affected = "/".join(MODES[m] for m in modes_used if m in selected)
                if affected and gain.value() == 0:
                    warnings.append(f"{name} = 0 pada {affected}. Aksi {action} nonaktif.")
        umax = round(limit * 10)
        if not self.confirm_limit(umax):
            return
        setup = [("CAL", "UMAX", umax),
                 ("DIR", 0 if kind == "BENCH" else self.direction.currentIndex()),
                 ("MODE", mode), ("TF", int(self.tf.value())), ("AW", int(self.aw.currentIndex() == 0))]
        if kind == "BENCH":
            setup.append(("GAINS", *[f"{g.value():.4f}" for g in self.gains]))
        self.proposal = None
        self.exp = Experiment(
            kind, self.send_experiment, self.recorder, mode=mode, base=base, step=step,
            ub=round(ub * 10), us=round(us * 10), hold=int(self.hold.value()),
            pid=self.target.currentIndex(), factor=(1, 2, 4)[self.preset.currentIndex()],
            tf=self.tf.value() / 1000, aw=self.aw.currentIndex() == 0, limit=limit,
            modes=modes[1:] if modes else [], bases=bases[1:], amp=round((us - ub) * 10),
            quantize=self.quant.isChecked,
        )
        self.set_running(True)
        self.experiment_warning = "Peringatan: " + " ".join(warnings) if warnings else ""
        if self.experiment_warning:
            self.notify(self.experiment_warning, "warn")
        self.send_experiment(setup, self.exp.begin_trial)
        self.refresh_enabled()

    def send_experiment(self, commands, on_ok):
        exp, link = self.exp, self.link
        epoch = link.epoch

        def finished(message=None, failure=None):
            # Sinyal Qt lama bisa baru diproses setelah STOP, reset atau sambung ulang.
            if self.exp is not exp or self.link is not link or link.epoch != epoch or not link.alive:
                return
            if message is not None:
                self.abort_job(message)
                return
            try:
                on_ok()
                self.drain(exp)
            except Exception as exc:
                self.abort_job(str(exc))

        self.send("exp", commands, on_ok=finished, on_fail=finished)

    def drain(self, exp):
        events, exp.out = exp.out, []
        for kind, *args in events:
            if kind == "note":
                if self.experiment_warning:
                    self.notify(f"{args[0]} · {self.experiment_warning}", "warn")
                else:
                    self.notify(args[0])
            elif kind == "repetition":
                name, mode, step, results, t, y = args
                self.compare.plot(t, y, pen=pg.intColor(mode, 5), name=name)
                self.add_row(name, mode, step, results)
            elif kind == "summary":
                self.add_row(*args)
            elif kind == "text":
                self.result.appendPlainText(args[0])
            elif kind == "record_error":
                self.result.appendPlainText(args[0])
                self.notify(args[0], "error")
            elif kind == "prediction":
                self.compare.plot(*args, pen=pg.mkPen(style.WARN, style=Qt.DashLine), name="Prediksi SIMC")
            elif kind == "proposal":
                self.proposal = tuple(args)
            elif kind == "done":
                if self.exp is exp:
                    self.exp = None
                self.notify(args[0], "ok")
        self.refresh_enabled()

    def add_row(self, name, mode, step, results):
        idx = self.table.rowCount()
        self.table.insertRow(idx)
        self.table.setItem(idx, 0, QTableWidgetItem(name))
        for col, (_, key, _) in enumerate(TABLE[1:], 1):
            item = QTableWidgetItem()
            if not mode and key in NOT_FOR_OL:
                item.setText("—")
                item.setToolTip(OL_NA)
            else:
                if key == "rpm_final":
                    vals = np.asarray([step - r["error_rpm"] for r in results], dtype=float)
                else:
                    vals = np.asarray([r[key] for r in results], dtype=float)
                if not np.all(np.isfinite(vals)):
                    item.setText("N/A")
                elif len(vals) == 1:
                    item.setText(f"{vals[0]:.3g}")
                else:
                    item.setText(f"{vals.mean():.3g} ± {vals.std(ddof=1):.2g}")
            self.table.setItem(idx, col, item)
        self.table.scrollToBottom()

    def accept(self):
        self.require_link()
        self.idle()
        if not self.proposal:
            raise ValueError("Jalankan step ID yang valid dahulu.")
        gains, mode = self.proposal
        answer = QMessageBox.question(self, "Konfirmasi SIMC",
                                      f"Terapkan {MODES[mode]} dengan gain {np.round(gains, 4)}?")
        if answer != QMessageBox.Yes:
            return

        def applied():
            self.mode.setCurrentIndex(mode)
            for w, v in zip(self.gains, gains):
                w.setValue(v)
            self.proposal = None
            self.refresh_enabled()
            self.notify("Gain SIMC diterapkan. Tekan START atau jalankan Benchmark untuk mengujinya.", "ok")

        self.send("accept", [("GAINS", *[f"{v:.4f}" for v in gains]), ("MODE", mode)],
                  self.acceptbtn, applied)

    # ------------------------------------------------------------ telemetri
    def poll(self):
        link = self.link
        if not link:
            return
        if not link.alive or time.monotonic() - self.last_rx > 2:
            self.disconnect("Telemetri terputus. Hubungkan kembali.")
            return
        self.check_events(link)
        changed = False
        while self.link is link:
            try:
                row = link.fq.get_nowait()
            except Empty:
                break
            changed = True
            self.on_frame(row)
        if changed and self.link is link:
            self.refresh_live()
        elif self.link is link and self.last_frame is not None:
            self.refresh_pwm()   # umur W tetap diperiksa walau F berhenti
        if self.link is link:
            self.check_events(link)

    def check_events(self, link):
        events = link.events
        while self.event_index < len(events):
            _, payload = events[self.event_index]
            self.event_index += 1
            if payload.split(",")[2:4] == ["STOP", "L"]:
                self.recorder.note(self.clock.elapsed / 1e6, payload)
                message = "STOP dari tombol lokal di modul (D26). Tunggu IDLE dan lepas tombol."
                self.close_limit_box()
                experiment = self.exp
                self.exp = None
                self.start_pending = False
                # Batalkan antrean sebelum mengizinkan batch baru. STOP ini juga
                # mengonfirmasi ke firmware bahwa PC sudah memproses D26.
                self.request_stop("STOP", local=True)
                with link.ack_cv:
                    if link.local_stop_index == self.event_index:
                        link.local_stop_index = 0
                error = self.close_recording("abort", message) if experiment is not None else ""
                self.notify(f"{message} {error}".strip(), "error" if error else "warn")
                self.refresh_enabled()

    def on_frame(self, row):
        self.last_rx = time.monotonic()
        self.frame_at = getattr(row, "received_at", self.last_rx)
        if self.clock.add(row[0], row[1], getattr(row, "epoch", None)):
            self.disconnect("MCU memulai sesi baru (reset). Hubungkan kembali.")
            return
        r = Fast(*row)
        self.last_frame = r
        if self.start_pending and r.st in (1, 4):
            self.start_pending = False
            self.refresh_enabled()
        # Frame IDLE lama bisa menunggu di fq sebelum STOP dikirim.
        if (self.stop_pending and self.stop_acked_at is not None and r.st in (0, 4)
                and r.u10 == 0 and getattr(row, "received_at", 0) > self.stop_acked_at):
            self.stop_pending = False
            self.refresh_enabled()
        if self.zero_samples is not None:
            self.zero_frame(r)
        self.trace.append((self.clock.elapsed / 1e6, r.pv10 / 10, r.sp, r.u10 / 10))
        try:
            self.recorder.write(row, self.clock.session)
        except (OSError, csv.Error, ValueError) as exc:
            message = f"Gagal menulis CSV: {exc}"
            if self.exp:
                self.abort_job(message)
            else:
                error = self.close_recording("abort", message)
                self.notify(f"{message} {error}".strip(), "error")
                self.refresh_enabled()
            return
        # stop_pending lepas hanya setelah ACK dan F baru. Abaikan IDLE lama di fq.
        if self.close_on_idle and not self.stop_pending and r.st == 0 and r.u10 == 0:
            error = self.close_recording("user_stop")
            if error:
                self.notify(error, "error")
            self.refresh_enabled()
        exp = self.exp
        if exp:
            try:
                exp.advance(row, self.clock.elapsed)
            except Exception as exc:
                self.drain(exp)
                self.abort_job(str(exc))
                return
            self.drain(exp)

    def refresh_pwm(self):
        r, link = self.last_frame, self.link
        now = time.monotonic()
        fresh = (link is not None and getattr(link, "wave", None)
                 and now - link.wave_at < 1 and now - self.frame_at < 1)
        self.show_pwm(link.wave if fresh else None, r.dr, r.u10)

    def refresh_live(self):
        r = self.last_frame
        if r is None:
            return
        t, pv, sp, u = np.array(self.trace).T
        for chart in (self.speed_chart, self.duty_chart):
            chart.getViewBox().time_bounds = (t[0], max(t[0] + .02, t[-1]))
        for line, data in zip(self.lines, (pv, sp, u)):
            line.setData(t, data)
        # Ikuti data lagi bila seluruh rentang yang digeser sudah keluar dari riwayat 30 s, atau
        # bila tampilan hasil zoom-out (tepi kanan melewati sampel terakhir) kini terlewati data.
        full = len(self.trace) == self.trace.maxlen
        for chart in (self.speed_chart, self.duty_chart):
            view = chart.getViewBox()
            right = view.viewRect().right()
            if full and right < t[0]:
                self.follow_live()
            elif not view.autoRangeEnabled()[0] and self.live_end is not None and self.live_end <= right < t[-1]:
                self.follow_live(pg.ViewBox.XAxis)
        self.live_end = t[-1]
        self.set_running(r.st in (1, 2, 3) or self.start_pending or self.stop_pending or self.exp is not None)
        self.refresh_pwm()
        self.rpm.setText(f"{r.rpm10 / 10:.1f} RPM")
        self.power.setText(f"Duty {r.u10 / 10:.1f}%  ·  {r.v_mV / 1000:.2f} V  ·  {r.i_mA} mA")
        fault = self.link.status.get("fault", "0") if self.link else "0"
        name = FAULTS[int(fault)] if fault.isdigit() and int(fault) < len(FAULTS) else fault
        self.state.setText(f"{MODES[r.md]} · DIR {r.dr} · SP {r.sp} RPM · fault {name}")
        if r.st != self.last_state:
            self.last_state = r.st
            self.set_badge(STATES[r.st], r.st)
            if r.st == 4:
                self.notify(f"FAULT {name}. Tunggu poros berhenti, atasi penyebabnya, lalu Clear fault.", "error")
            self.refresh_enabled()

    def showEvent(self, event):
        super().showEvent(event)
        # Tombol Hubungkan/Putuskan setinggi kotak port (ukuran baru pasti setelah QSS diterapkan).
        self.connbtn.setFixedHeight(self.port.sizeHint().height())

    def closeEvent(self, event):
        self.port_timer.stop()
        self.close_replay()
        self.close_limit_box()
        self.exp = None
        if self.link:
            self.worker.close("")
        try:
            error = self.close_recording("app_closed")
            if error:
                print(error, file=sys.stderr)
        finally:
            self.worker.shutdown()
            event.accept()


def single_instance():
    lock = QLockFile(os.path.join(QDir.tempPath(), "pens_drivelab.lock"))
    lock.setStaleLockTime(0)  # lock aplikasi yang crash tetap dikenali lewat PID
    return lock if lock.tryLock(0) else None


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyleSheet(style.STYLE)
    instance = single_instance()
    if instance is None:
        QMessageBox.warning(None, "PENS DriveLab",
                            "PENS DriveLab sudah terbuka. Tutup jendela lain dulu: "
                            "COM10 hanya bisa dipakai satu aplikasi.")
        sys.exit(1)
    window = Dashboard()
    window.show()
    code = app.exec()
    instance.unlock()
    sys.exit(code)
