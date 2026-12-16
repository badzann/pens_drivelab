"""Pemutar CSV DriveLab. Hanya membaca frame rekaman, tanpa akses serial."""

import csv
import time
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QObject, QThreadPool, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

import style
from experiment import MODES
from protocol import COLUMNS, Fast
from timeline import Timeline


@dataclass
class Recording:
    times: np.ndarray
    frames: list
    gaps: np.ndarray
    lost: int


def read_recording(path, cancelled=lambda: False):
    """Baca kedua format DriveLab. Timeline menangani rollover seq dan micros()."""
    clock = Timeline()
    frames, times, gaps = [], [], []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if header not in (COLUMNS, COLUMNS + ["session"]):
            raise ValueError("Pilih CSV rekaman DriveLab dengan 13 atau 14 kolom.")
        for fields in reader:
            if not fields:
                continue
            if cancelled():
                return None
            try:
                if len(fields) != len(header):
                    raise ValueError
                values = list(map(int, fields))
                f = Fast(*values[:13])
                if (not 0 <= f.seq < 65536 or not 0 <= f.t_us < 2**32
                        or f.st not in range(5) or f.md not in range(5) or f.dr not in (0, 1)
                        or not 0 <= f.u10 <= 1000 or min(f.fl, f.sp, f.v_mV) < 0
                        or any(abs(v) >= 2**32 for v in values)):
                    raise ValueError
            except ValueError:
                raise ValueError(f"Data tidak valid di baris {reader.line_num}.") from None
            previous_lost = clock.lost
            session = values[13] if len(values) == 14 else None
            if clock.add(f.seq, f.t_us, session):
                raise ValueError(f"Sesi atau urutan waktu berubah di baris {reader.line_num}.")
            if clock.elapsed > 2_147_483_647_000:
                raise ValueError("Durasi melebihi kapasitas timeline.")
            frames.append(f)
            times.append(clock.elapsed)
            gaps.append(clock.lost != previous_lost)
    if len(frames) < 2:
        raise ValueError("Rekaman perlu sedikitnya dua sampel.")
    return Recording(np.array(times, dtype=np.int64), frames, np.array(gaps), clock.lost)


class CSVLoader(QObject):
    """Jangan tampilkan hasil lama setelah drop berikutnya atau saat mulai koneksi."""

    ready = Signal(int, object, object)
    request = 0

    def cancel(self):
        self.request += 1

    def load(self, path):
        self.cancel()
        request = self.request

        def read():
            try:
                result = read_recording(path, lambda: request != self.request)
            except (OSError, ValueError, csv.Error) as exc:
                result = str(exc)
            if result is not None and request == self.request:
                self.ready.emit(request, path, result)

        QThreadPool.globalInstance().start(read)


class ReplayPage(QWidget):
    def __init__(self, chart):
        super().__init__()
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self.advance)
        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        self.filename = QLabel()
        self.filename.setTextFormat(Qt.PlainText)
        self.filename.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.state = QLabel()
        self.state.setStyleSheet(f"color:{style.ACCENT}; font-weight:600")
        head.addWidget(self.filename, 1)
        head.addWidget(self.state)
        layout.addLayout(head)
        self.values = QLabel()
        self.values.setObjectName("sub")
        layout.addWidget(self.values)

        self.speed = chart("Kecepatan (RPM)")
        self.speed.hideAxis("bottom")
        self.pv = self.speed.plot(name="PV", pen=pg.mkPen(style.ACCENT, width=2))
        self.sp = self.speed.plot(name="Setpoint", pen=pg.mkPen(style.WARN, width=2))
        layout.addWidget(self.speed, 3)
        row = QHBoxLayout()
        self.measure = QComboBox()
        self.measure.addItems(["Duty (%)", "Tegangan (V)", "Arus (mA)"])
        self.measure.currentIndexChanged.connect(self.draw_signal)
        row.addWidget(self.measure)
        self.summary = QLabel()
        self.summary.setObjectName("sub")
        row.addStretch()
        row.addWidget(self.summary)
        layout.addLayout(row)
        self.signal = chart("Duty (%)")
        self.signal.setLabel("bottom", "Waktu rekaman (s)")
        self.signal.getPlotItem().legend.hide()
        self.curve = self.signal.plot(pen=pg.mkPen("#8eb3f8", width=2))
        layout.addWidget(self.signal, 2)
        self.markers = []
        for plot in (self.speed, self.signal):
            plot.getAxis("left").setWidth(82)
            plot.setDownsampling(auto=False)
            marker = pg.InfiniteLine(angle=90, pen=pg.mkPen(style.TEXT, width=1, style=Qt.DashLine))
            plot.addItem(marker, ignoreBounds=True)
            self.markers.append(marker)

        controls = QHBoxLayout()
        self.play = QPushButton("Putar")
        self.play.setMinimumWidth(88)
        self.play.clicked.connect(self.toggle)
        start = QPushButton("Dari awal")
        start.clicked.connect(lambda: self.slider.setValue(0))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("Posisi rekaman")
        self.slider.setSingleStep(20)
        self.slider.setPageStep(1000)
        self.slider.valueChanged.connect(self.seek)
        self.position = QLabel()
        self.rate = QComboBox()
        for rate in (.25, .5, 1, 2, 4):
            self.rate.addItem(f"{rate:g}×", rate)
        self.rate.setCurrentIndex(2)
        self.rate.setAccessibleName("Laju pemutaran")
        for item in (self.play, start, self.slider, self.position, self.rate):
            controls.addWidget(item)
        layout.addLayout(controls)

    def start(self, path, data):
        self.pause()
        self.data = data
        self.filename.setText(path.name)
        self.filename.setToolTip(str(path))
        info = f"{len(data.frames)} sampel"
        if data.lost:
            info += f"  ·  {data.lost} hilang"
        self.summary.setText(info)
        end = data.times[-1] / 1e6
        for chart in (self.speed, self.signal):
            chart.getViewBox().time_bounds = (0, end)
        self.reset_view()
        self.x = data.times / 1e6
        # Sisipkan pemutus di antara sampel agar garis tidak melintasi data hilang.
        self.breaks = np.flatnonzero(data.gaps)
        self.plot_x = np.insert(self.x, self.breaks, self.x[self.breaks])
        self.draw_curve(self.pv, [r.pv10 / 10 for r in data.frames])
        self.draw_curve(self.sp, [r.sp for r in data.frames])
        self.draw_signal()
        self.slider.setMaximum(int((data.times[-1] + 999) // 1000))
        self.slider.setValue(0)
        self.seek(0)
        self.toggle()

    def draw_curve(self, curve, values):
        y = np.insert(np.asarray(values, dtype=float), self.breaks, np.nan)
        curve.setData(self.plot_x, y, connect="finite")

    def draw_signal(self):
        name, scale = (("u10", 10), ("v_mV", 1000), ("i_mA", 1))[self.measure.currentIndex()]
        self.signal.setLabel("left", self.measure.currentText())
        self.signal.getViewBox().enableAutoRange(pg.ViewBox.YAxis)
        self.draw_curve(self.curve, [getattr(f, name) / scale for f in self.data.frames])

    def reset_view(self):
        for chart in (self.speed, self.signal):
            chart.enableAutoRange()

    def pause(self):
        self.timer.stop()
        self.play.setText("Putar")

    def hideEvent(self, event):
        self.pause()
        super().hideEvent(event)

    def toggle(self):
        if self.timer.isActive():
            self.pause()
            return
        if self.slider.value() == self.slider.maximum():
            self.slider.setValue(0)
        self.last_tick = time.monotonic()
        self.play.setText("Jeda")
        self.timer.start()

    def advance(self):
        now = time.monotonic()
        elapsed = (now - self.last_tick) * self.rate.currentData() * 1000
        self.last_tick = now
        if not self.slider.isSliderDown():
            self.cursor = min(self.slider.maximum(), self.cursor + elapsed)
            value = int(self.cursor)
            if value != self.slider.value():
                self.slider.blockSignals(True)
                self.slider.setValue(value)
                self.slider.blockSignals(False)
                self.render(value)

    def seek(self, ms):
        self.cursor = ms
        self.render(ms)

    def render(self, ms):
        data = self.data
        us = min(ms * 1000, data.times[-1])
        if ms == self.slider.maximum():
            self.pause()
        self.position.setText(f"{us / 1e6:.2f} / {data.times[-1] / 1e6:.2f} s")
        for marker in self.markers:
            marker.setValue(us / 1e6)
        index = data.times.searchsorted(us, side="right") - 1
        if (index + 1 < len(data.frames) and data.gaps[index + 1]
                and us - data.times[index] >= 20000):
            self.state.setText("Data hilang")
            self.values.setText("RPM —     SP —     Duty —     V —     mA —")
            return
        r = data.frames[index]
        state = ("IDLE", "RUNNING", "REVERSING", "TUNING", "FAULT")[r.st]
        if r.fl & 32:
            state = "STOPPING"
        self.state.setText(f"{MODES[r.md]}  ·  {'CCW' if r.dr else 'CW'}  ·  {state}")
        self.values.setText(f"Poros {r.rpm10 / 10:.1f} RPM    PV {r.pv10 / 10:.1f}    SP {r.sp}    "
                            f"Duty {r.u10 / 10:.1f}%    {r.v_mV / 1000:.2f} V    {r.i_mA} mA")
