import csv
import json
import random
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QFrame,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QSplitter,
    QComboBox,
    QDoubleSpinBox,
    QLineEdit,
    QTabWidget,
    QPlainTextEdit,
    QMessageBox,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QCheckBox,
)
from PySide6.QtCore import QVariantAnimation
from PySide6.QtGui import QColor
from serial.tools.list_ports import comports
from analysis import tune, metrics, predict, segments
from protocol import Fast, COLUMNS

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from drivelab_probe import Link, open_port, STATES
from timeline import Timeline

TEAL = "#4edcc4"
STYLE = """
QWidget {background:#10181d;color:#e7f1f3;font:10pt 'Segoe UI';}
QFrame#panel {background:#172328;border:1px solid #324248;border-radius:9px;}
QFrame#panel QLabel {background:transparent;}
QLabel#title {font-size:21pt;font-weight:650;}
QLabel#rpm {font-size:42pt;font-weight:650;color:#4edcc4;}
QLabel#banner {color:#ffc8c6;background:#48252c;padding:7px;border-radius:4px;}
QPushButton {background:#21413e;color:#adf6e5;border:1px solid #406761;border-radius:5px;padding:6px 14px;}
QPushButton:hover {background:#2a5650;border-color:#4edcc4;}
QPushButton:pressed {background:#143230;padding-top:8px;padding-bottom:4px;}
QPushButton#run {font-weight:650;min-width:90px;}
QPushButton#run[running="true"] {background:#7a2a30;color:#ffd9d7;border-color:#c0555c;}
QPushButton#run[running="true"]:hover {background:#923840;}
QPushButton#run[running="true"]:pressed {background:#4f1a1f;}
QSlider::groove:horizontal {height:5px;background:#34464e;}
QSlider::handle:horizontal {background:#4edcc4;width:13px;margin:-5px 0;border-radius:5px;}
"""


def label(text, name):
    widget = QLabel(text)
    widget.setObjectName(name)
    return widget


def panel():
    widget = QFrame()
    widget.setObjectName("panel")
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(18, 18, 18, 18)
    layout.setSpacing(10)
    return widget, layout


MODES = ["OL", "P", "PI", "PD", "PID"]


def number(low, high, value, digits=0):
    field = QDoubleSpinBox()
    field.setDecimals(digits)
    field.setRange(low, high)
    field.setValue(value)
    field.setSingleStep(10 ** -min(2, digits))
    return field


class Dashboard(QWidget):
    def __init__(self):
        super().__init__()
        self.link = None
        self.clock = Timeline()
        self.trace = deque(maxlen=1500)
        self.close_on_idle = False
        self.file = None
        self.job = None
        self.proposal = None
        self.last_frame = None
        self.output = ROOT / "runs"
        self.last_rx = 0
        self.setWindowTitle("PENS DriveLab")
        self.resize(1150, 780)
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        root.addLayout(top)
        top.addWidget(label("PENS DriveLab", "title"))
        top.addStretch()
        self.port = QComboBox()
        self.port.setEditable(True)
        self.port.addItems(
            list(dict.fromkeys([p.device for p in comports()] + ["COM10"]))
        )
        top.addWidget(self.port)
        self.button(top, "Hubungkan / putus", self.connect_port)
        self.state = QLabel("Offline")
        root.addWidget(self.state)
        split = QSplitter()
        root.addWidget(split, 1)
        left, box = panel()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(left)
        split.addWidget(scroll)
        self.rpm = label("—", "rpm")
        box.addWidget(self.rpm)
        self.power = QLabel("RPM aktual")
        box.addWidget(self.power)
        f = QFormLayout()
        box.addLayout(f)
        self.mode = QComboBox()
        self.mode.addItems(MODES)
        self.direction = QComboBox()
        self.direction.addItems(["Forward / CW", "Reverse / CCW"])
        self.sp = number(0, 3500, 1000)
        self.pwm = number(0, 100, 15, 1)
        self.limit = number(0, 100, 15, 1)
        self.limit.setToolTip("Batas awal yang sudah diuji 15%. Sesuaikan setelah G4.")
        self.tf = number(20, 500, 60)
        self.aw = QComboBox()
        self.aw.addItems(["ON", "OFF"])
        self.gains = [number(0, v, d, 4) for v, d in zip([10, 100, 5], [0.5, 0, 0])]
        for name, field in zip(
            [
                "Mode",
                "Arah",
                "Setpoint (RPM)",
                "PWM manual (%)",
                "Batas duty (%)",
                "Kp",
                "Ki (1/s)",
                "Kd (s)",
            ],
            [self.mode, self.direction, self.sp, self.pwm, self.limit, *self.gains],
        ):
            f.addRow(name, field)
        f.addRow("Filter D (ms)", self.tf)
        f.addRow("Anti-windup", self.aw)
        self.button(box, "Terapkan kontrol", self.apply)
        self.runbtn = self.button(box, "START", self.toggle_run)
        self.runbtn.setObjectName("run")
        self.runbtn.setProperty("running", False)
        self.button(box, "Clear fault", lambda: self.cmd("CLEAR"))
        self.recbtn = self.button(box, "Rekam CSV", self.toggle_record)
        box.addStretch()
        tabs = QTabWidget()
        split.addWidget(tabs)
        split.setSizes([335, 780])
        live, graphs = panel()
        tabs.addTab(live, "Live")
        self.lines = []
        for title, signals in [
            ("Kecepatan (RPM)", [("PV", TEAL), ("Setpoint", "#ffcd75")]),
            ("Duty (%)", [("PWM", "#8eb3f8")]),
        ]:
            chart = self.chart(title)
            graphs.addWidget(chart)
            chart.addLegend()
            for name, color in signals:
                self.lines.append(chart.plot(name=name, pen=pg.mkPen(color, width=2)))
        exp, layout = panel()
        tabs.addTab(exp, "Benchmark / Auto-Tune")
        ef = QFormLayout()
        layout.addLayout(ef)
        self.base = number(0, 3499, 1000)
        self.step = number(1, 3500, 2500)
        self.ub = number(0, 99, 5, 1)
        self.us = number(0.1, 100, 15, 1)
        self.points = QLineEdit()
        self.points.setPlaceholderText("Contoh 10, 25, 40 · isi setelah uji statis")
        ef.addRow("Baseline ID tambahan (%)", self.points)
        self.hold = number(3, 60, 6)
        self.target = QComboBox()
        self.target.addItems(["PI", "PID"])
        self.preset = QComboBox()
        self.preset.addItems(["Agresif", "Seimbang", "Konservatif"])
        self.preset.setCurrentIndex(1)
        for name, field in [
            ("Benchmark baseline / step (RPM)", (self.base, self.step)),
            ("ID atau OL baseline / step (%)", (self.ub, self.us)),
            ("Durasi tiap fase ID (s)", (self.hold,)),
            ("Auto-tune untuk", (self.target, self.preset)),
        ]:
            group = QHBoxLayout()
            for w in field:
                group.addWidget(w)
            ef.addRow(name, group)
        self.quant = QCheckBox("Prediksi dengan kuantisasi PWM dan encoder")
        ef.addRow(self.quant)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.button(buttons, "Benchmark 3×", lambda: self.experiment("BENCH"))
        self.button(buttons, "5 mode × 3", lambda: self.suite())
        self.button(buttons, "Step ID + SIMC 3×", lambda: self.experiment("ID"))
        self.button(buttons, "Terapkan usulan", self.accept)
        self.compare = self.chart("Respons step (RPM)")
        self.compare.addLegend()
        layout.addWidget(self.compare)
        self.table = QTableWidget(0, 7)
        self.table.setMaximumHeight(125)
        self.table.setHorizontalHeaderLabels(
            [
                "Mode",
                "Rise (s)",
                "OS (%)",
                "Settling (s)",
                "Error (RPM)",
                "IAE",
                "TV duty",
            ]
        )
        layout.addWidget(self.table)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setMaximumHeight(145)
        layout.addWidget(self.result)
        self.note = QLabel("Pilih Programming Port Arduino Due.")
        self.note.setWordWrap(True)
        root.addWidget(self.note)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(40)

    def chart(self, title):
        c = pg.PlotWidget(background="#111c20")
        c.setLabel("left", title)
        c.setLabel("bottom", "Waktu MCU (s)")
        c.showGrid(x=True, y=True, alpha=0.16)
        return c

    def button(self, layout, title, callback):
        b = QPushButton(title)
        layout.addWidget(b)

        def invoke():
            try:
                callback()
            except Exception as exc:
                self.note.setText(str(exc))

        flash = QVariantAnimation(b, startValue=QColor("#4edcc4"), endValue=QColor("#21413e"), duration=350)

        def paint(color):
            b.setStyleSheet(f"background:{color.name()};color:#10181d;")

        flash.valueChanged.connect(paint)
        flash.finished.connect(lambda: b.setStyleSheet(""))
        b.pressed.connect(flash.stop)
        b.clicked.connect(flash.start)
        b.clicked.connect(invoke)
        return b

    def cmd(self, *args):
        if not self.link or not self.link.alive:
            raise ValueError("Hubungkan Arduino Due.")
        code, detail = self.link.command(*args)
        if code:
            raise ValueError(f"{args[0]} ditolak ({code}) {detail}")

    def connect_port(self):
        if self.link:
            self.disconnect()
            return
        port = self.port.currentText().strip()
        if not port or port.startswith("exec:"):
            raise ValueError("Pilih port serial fisik.")
        self.attach(open_port(port))

    def attach(self, port):
        self.link = Link(port)
        try:
            calfile = ROOT / "calibration.json"
            calibration = json.loads(calfile.read_text()) if calfile.exists() else {}
            self.link.connect(cal=calibration)
            self.calibration = calibration
            self.cmd("GET", "STATUS")
            deadline = time.monotonic() + 1
            while (
                not self.link.status or not self.link.ident
            ) and time.monotonic() < deadline:
                time.sleep(0.01)
            if not self.link.ident or self.link.ident[:3] != ["PDL", "1", "D2.0"]:
                raise ValueError("Upload firmware DriveLab D2.0.")
            status = self.link.status
            if not status:
                raise ValueError("Status firmware belum diterima.")
            for field, key in zip(self.gains, ("kp", "ki", "kd")):
                field.setValue(float(status[key]))
            self.mode.setCurrentIndex(int(status["md"]))
            self.direction.setCurrentIndex(int(status["dr"]))
            self.tf.setValue(float(status["tf_ms"]))
            self.aw.setCurrentIndex(0 if int(status["aw"]) else 1)
            while not self.link.fq.empty():
                self.link.fq.get_nowait()
            self.clock = Timeline()
            self.trace.clear()
            self.last_frame = None
            self.last_rx = time.monotonic()
            self.state.setText("Terhubung")
            self.note.setText("Siap menerima telemetri.")
        except Exception:
            self.disconnect()
            raise

    def disconnect(self):
        self.job = None
        self.proposal = None
        try:
            if self.link and self.link.alive:
                self.cmd("BYE")
        except (OSError, TimeoutError):
            pass
        finally:
            if self.link:
                self.link.close()
            self.link = None
            self.end_record()
            self.last_frame = None
            self.trace.clear()
            self.state.setText("Offline")
            self.set_running(False)
            self.rpm.setText("—")
            for line in self.lines:
                line.setData([], [])

    def idle(self):
        if (
            not self.last_frame
            or self.last_frame.st != 0
            or abs(self.last_frame.rpm10) >= 300
        ):
            raise ValueError("Tunggu IDLE dan poros berhenti.")
        if self.job:
            raise ValueError("Eksperimen sedang berjalan.")

    def apply(self):
        if self.job:
            raise ValueError("Parameter terkunci selama eksperimen.")
        idle = self.last_frame and self.last_frame.st == 0
        mode = self.mode.currentIndex()
        if not mode and self.pwm.value() > self.limit.value():
            raise ValueError("PWM melebihi batas duty.")
        if idle:
            self.cmd("CAL", "UMAX", round(self.limit.value() * 10))
        self.cmd("GAINS", *[f"{g.value():.4f}" for g in self.gains])
        self.cmd("TF", int(self.tf.value()))
        self.cmd("AW", int(self.aw.currentIndex() == 0))
        self.cmd("SP", int(self.sp.value()))
        self.cmd("MODE", mode)
        self.cmd("DIR", self.direction.currentIndex())
        if not mode:
            self.cmd("PWM", round(self.pwm.value() * 10))
        self.note.setText("Parameter diterima firmware.")

    def toggle_run(self):
        f = self.last_frame
        if f is not None and f.st in (1, 2, 3):
            self.stop()
        else:
            self.start()

    def set_running(self, running):
        if bool(self.runbtn.property("running")) == running:
            return
        self.runbtn.setText("STOP" if running else "START")
        self.runbtn.setProperty("running", running)
        self.runbtn.style().unpolish(self.runbtn)
        self.runbtn.style().polish(self.runbtn)

    def start(self):
        self.idle()
        self.apply()
        self.cmd("START")

    def stop(self):
        active_test = bool(self.job)
        self.job = None
        try:
            self.cmd("STOP")
        except Exception:
            self.disconnect()
            raise
        self.close_on_idle = active_test
        self.note.setText("STOP diterima. Pantau IDLE dan RPM.")

    def record(self, kind, extra=None):
        self.output.mkdir(exist_ok=True, parents=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.path = self.output / f"{stamp}_{kind}.csv"
        meta = dict(
            source="fixture" if hasattr(self.link.port, "p") else "hardware",
            started_at=stamp,
            test_type=kind,
            firmware=self.link.ident,
            status=self.link.status,
            calibration=self.calibration,
            protocol=extra or {},
            session=self.clock.session,
        )
        self.path.with_suffix(".json").write_text(json.dumps(meta, indent=2))
        self.file = self.path.open("x", newline="")
        self.writer = csv.writer(self.file)
        self.writer.writerow(COLUMNS + ["session"])
        self.recbtn.setText("Selesai merekam")

    def end_record(self):
        self.close_on_idle = False
        if self.file:
            self.file.close()
            self.file = None
        self.recbtn.setText("Rekam CSV")

    def toggle_record(self):
        if self.job:
            raise ValueError("Eksperimen merekam otomatis.")
        if self.file:
            self.end_record()
        elif self.link:
            self.record("manual")

    def suite(self):
        modes = list(range(5))
        random.shuffle(modes)
        self.experiment("BENCH", modes)

    def experiment(self, kind, modes=None):
        self.idle()
        if self.file:
            raise ValueError("Selesaikan rekaman manual dahulu.")
        mode = 0 if kind == "ID" else (modes[0] if modes else self.mode.currentIndex())
        ub, us = self.ub.value(), self.us.value()
        bases = [ub]
        if kind == "ID" and self.points.text().strip():
            bases += list(
                dict.fromkeys(
                    float(x.strip())
                    for x in self.points.text().split(",")
                    if float(x.strip()) != ub
                )
            )
        if any(not (0 <= x < x + us - ub <= self.limit.value()) for x in bases) and (
            kind == "ID" or modes
        ):
            raise ValueError("Rentang PWM melewati batas duty")
        if not mode and not (ub < us <= self.limit.value()):
            raise ValueError("Periksa baseline, step PWM, dan batas duty.")
        if self.step.value() <= self.base.value():
            raise ValueError("RPM step harus lebih tinggi dari baseline.")
        self.cmd("CAL", "UMAX", round(self.limit.value() * 10))
        self.cmd("DIR", 0 if kind == "BENCH" else self.direction.currentIndex())
        self.cmd("MODE", mode)
        self.cmd("TF", int(self.tf.value()))
        self.cmd("AW", int(self.aw.currentIndex() == 0))
        if kind == "BENCH":
            self.cmd("GAINS", *[f"{g.value():.4f}" for g in self.gains])
        self.proposal = None
        self.job = dict(
            kind=kind,
            mode=mode,
            base=int(self.base.value()),
            step=int(self.step.value()),
            ub=round(ub * 10),
            us=round(us * 10),
            hold=int(self.hold.value()),
            runs=[],
            phase=0,
            rows=[],
            origin=None,
            pid=self.target.currentIndex(),
            factor=(1, 2, 4)[self.preset.currentIndex()],
            tf=self.tf.value() / 1000,
            aw=self.aw.currentIndex() == 0,
            limit=self.limit.value(),
            results=[],
            modes=modes[1:] if modes else [],
            bases=bases[1:],
            models=[],
            amp=round((us - ub) * 10),
        )
        try:
            self.begin_trial()
        except Exception:
            self.abort_job()
            raise

    def begin_trial(self):
        j = self.job
        self.cmd("SP", j["base"])
        if not j["mode"]:
            self.cmd("PWM", j["ub"])
        self.record(
            j["kind"],
            {
                k: v
                for k, v in j.items()
                if k not in ("rows", "runs", "results", "models")
            },
        )
        self.cmd("TEST", "BEGIN", j["kind"])
        j.update(phase=1, rows=[], origin=None)
        self.note.setText(f"{j['kind']} · ulangan {len(j['runs']) + 1}/3")

    def advance(self, row):
        j = self.job
        if row[2] == 4:
            raise ValueError("FAULT saat eksperimen.")
        if j["phase"] == 0:
            if row[2] == 0 and abs(row[6]) < 300:
                if len(j["runs"]) == 3:
                    self.finish()
                else:
                    self.begin_trial()
            return
        phase = (row[12] >> 6) & 3
        if not phase:
            if j["origin"] is not None:
                raise ValueError("Eksperimen dihentikan di firmware.")
            return
        j["rows"].append(row)
        if phase != j["phase"]:
            return
        if j["origin"] is None:
            if phase != 1 and not row[12] & 256:
                return
            j["origin"] = self.clock.elapsed
        duration = j["hold"] if j["kind"] == "ID" else (6 if phase == 1 else 12)
        if self.clock.elapsed - j["origin"] < duration * 1e6:
            return
        if phase == 1 or (phase == 2 and j["kind"] == "ID"):
            following = phase + 1
            self.cmd("TEST", "PHASE", following)
            if j["mode"]:
                self.cmd("SP", j["step"] if following == 2 else j["base"])
            else:
                self.cmd("PWM", j["us"] if following == 2 else j["ub"])
            j.update(phase=following, origin=None)
        else:
            self.cmd("TEST", "END")
            self.end_record()
            j["runs"].append(j["rows"])
            j.update(phase=0, origin=None)
            if j["kind"] == "BENCH":
                m = metrics(j["rows"], j["step"], j["base"])
                j["results"].append(m)
                self.add_row(f"{MODES[j['mode']]} #{len(j['runs'])}", [m])
                t, a, _ = segments(j["rows"], 2)
                self.compare.plot(
                    t,
                    a[:, 7] / 10,
                    pen=pg.intColor(j["mode"], 5),
                    name=f"{MODES[j['mode']]} #{len(j['runs'])}",
                )
                self.path.with_suffix(".metrics.json").write_text(
                    json.dumps(
                        {k: float(v) if np.isfinite(v) else None for k, v in m.items()},
                        indent=2,
                    )
                )

    def add_row(self, name, results):
        idx = self.table.rowCount()
        self.table.insertRow(idx)
        self.table.setItem(idx, 0, QTableWidgetItem(name))
        for col, key in enumerate(
            ("rise_s", "OS_pct", "settle_s", "error_rpm", "IAE", "TV_pct"), 1
        ):
            vals = np.asarray([r[key] for r in results], dtype=float)
            if not np.all(np.isfinite(vals)):
                text = "N/A"
            elif len(vals) == 1:
                text = f"{vals[0]:.3g}"
            else:
                text = f"{vals.mean():.3g} ± {vals.std(ddof=1):.2g}"
            self.table.setItem(idx, col, QTableWidgetItem(text))
        self.table.scrollToBottom()

    def finish(self):
        j = self.job
        self.job = None
        if j["kind"] == "ID":
            model, g, r2 = tune(j["runs"], j["pid"], j["factor"])
            meanrpm = np.mean(
                [np.mean(segments(run, 2)[2][:, 7]) / 10 for run in j["runs"]]
            )
            j["models"].append(
                (meanrpm, model, g, r2, meanrpm / 40 - model[0] * j["ub"] / 10)
            )
            self.result.appendPlainText(
                f"ID @ {meanrpm:.0f} RPM · K={model[0]:.3g}, τ={model[1]:.3g}, θ={model[2]:.3g}, R²={r2:.3f}"
            )
            if j["bases"]:
                j["ub"] = round(10 * j["bases"].pop(0))
                j["us"] = j["ub"] + j["amp"]
                j["runs"] = []
                self.job = j
                self.begin_trial()
                return
            _, model, g, r2, offset = min(
                j["models"], key=lambda item: abs(item[0] - 2000)
            )
            t, y = predict(
                model,
                g,
                j["base"],
                j["step"],
                j["limit"],
                tf=j["tf"],
                aw=j["aw"],
                offset=offset,
                quantize=self.quant.isChecked(),
            )
            self.compare.plot(
                t, y, pen=pg.mkPen("#ffc86c", style=Qt.DashLine), name="Prediksi SIMC"
            )
            outside = np.flatnonzero(
                abs(y - j["step"]) > 0.02 * (j["step"] - j["base"])
            )
            settling = (
                f"{t[outside[-1] + 1]:.2f} s"
                if len(outside) and outside[-1] + 1 < len(t)
                else ("0 s" if not len(outside) else ">12 s")
            )
            os = 100 * max(0, y.max() - j["step"]) / (j["step"] - j["base"])
            self.proposal = (g, 4 if j["pid"] else 2)
            self.result.appendPlainText(
                f"K, τ, θ = {np.round(model, 4)} · R² min {r2:.4f}\nKp, Ki, Kd = {np.round(g, 4)}\nPrediksi OS {os:.1f}%, settling {settling}"
            )
        else:
            self.result.appendPlainText(MODES[j["mode"]] + " · rerata ± SD (3 ulangan)")
            for key in j["results"][0]:
                vals = np.asarray([m[key] for m in j["results"]])
                vals = vals[np.isfinite(vals)]
                self.result.appendPlainText(
                    f"{key}  {vals.mean():.3g} ± {vals.std(ddof=1):.2g}"
                    if len(vals) > 1
                    else f"{key}  N/A"
                )
            self.add_row(f"{MODES[j['mode']]} rerata", j["results"])
            if j["modes"]:
                j["mode"] = j["modes"].pop(0)
                self.cmd("MODE", j["mode"])
                j["runs"] = []
                j["results"] = []
                self.job = j
                self.begin_trial()
                return
        self.note.setText("Eksperimen selesai. Rekaman tersimpan di folder runs.")

    def accept(self):
        self.idle()
        if not self.proposal:
            raise ValueError("Jalankan step ID yang valid dahulu.")
        gains, mode = self.proposal
        if (
            QMessageBox.question(
                self,
                "Konfirmasi SIMC",
                f"Terapkan {MODES[mode]} dengan gain {np.round(gains, 4)}?",
            )
            == QMessageBox.Yes
        ):
            self.cmd("GAINS", *[f"{v:.4f}" for v in gains])
            self.cmd("MODE", mode)
            self.mode.setCurrentIndex(mode)
            for w, v in zip(self.gains, gains):
                w.setValue(v)
            self.proposal = None
            self.note.setText("Gain SIMC diterapkan.")

    def abort_job(self):
        self.job = None
        self.proposal = None
        try:
            self.cmd("ABORT")
        finally:
            self.end_record()

    def poll(self):
        if not self.link:
            return
        try:
            if not self.link.alive or time.monotonic() - self.last_rx > 2:
                self.disconnect()
                raise ValueError("Telemetri terputus. Hubungkan kembali.")
            changed = False
            while not self.link.fq.empty():
                row = self.link.fq.get_nowait()
                self.last_rx = time.monotonic()
                if self.clock.add(row[0], row[1], getattr(row, "epoch", None)):
                    self.disconnect()
                    raise ValueError("MCU memulai sesi baru. Hubungkan kembali.")
                r = Fast(*row)
                self.last_frame = r
                self.trace.append(
                    (self.clock.elapsed / 1e6, r.pv10 / 10, r.sp, r.u10 / 10)
                )
                if self.file:
                    self.writer.writerow([*row, self.clock.session])
                if self.close_on_idle and r.st == 0 and r.u10 == 0:
                    self.end_record()
                if self.job:
                    self.advance(row)
                changed = True
            if changed:
                r = self.last_frame
                t, pv, sp, u = np.array(self.trace).T
                for line, data in zip(self.lines, (pv, sp, u)):
                    line.setData(t, data)
                self.set_running(r.st in (1, 2, 3))
                self.rpm.setText(f"{r.rpm10 / 10:.1f} RPM")
                self.power.setText(
                    f"PWM {r.u10 / 10:.1f}%   ·   {r.v_mV / 1000:.2f} V   ·   {r.i_mA} mA"
                )
                self.state.setText(
                    f"{STATES[r.st]}   ·   {MODES[r.md]}   ·   DIR {r.dr}   ·   SP {r.sp} RPM   ·   fault {self.link.status.get('fault', '—')}"
                )
        except Exception as exc:
            if self.job:
                try:
                    self.abort_job()
                except Exception:
                    pass
            self.note.setText(str(exc))

    def closeEvent(self, event):
        try:
            self.disconnect()
        finally:
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = Dashboard()
    window.show()
    sys.exit(app.exec())
