"""Uji dashboard dengan port palsu: GUI tetap responsif, tombol sibuk, STOP, CSV, satu instance."""

import csv
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dashboard import Dashboard, QApplication, single_instance  # noqa: E402
from fake_port import FakePort  # noqa: E402
from test_worker import Pump, app  # noqa: E402,F401


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.win = Dashboard()
        self.win.output = Path(self.tmp.name)
        self.pump = Pump()

    def tearDown(self):
        self.win.close()
        self.tmp.cleanup()

    def connect(self, port):
        self.port = port
        self.win.attach(lambda: port)
        self.assertTrue(self.pump.until(lambda: self.win.last_frame is not None, 6), self.win.note.text())
        self.pump.gap = 0

    def test_apply_with_slow_ack_keeps_gui_responsive(self):
        self.connect(FakePort(delay={"GAINS": 0.4, "SP": 0.4, "MODE": 0.4}))
        self.win.mode.setCurrentIndex(2)
        start = time.monotonic()
        self.win.applybtn.click()
        self.assertFalse(self.win.applybtn.isEnabled(), "tombol harus sibuk selama perintah berjalan")
        self.assertTrue(self.win.runbtn.isEnabled(), "START/STOP tidak boleh ikut nonaktif")
        self.assertTrue(self.pump.until(lambda: self.win.applybtn.isEnabled(), 8))
        self.assertGreater(time.monotonic() - start, 1.0)
        self.assertEqual(self.win.note.text(), "Parameter diterima firmware.")
        self.assertEqual(self.win.applybtn.text(), "Terapkan kontrol")
        sent = [v for v in self.port.ids.values()]
        self.assertEqual(sent[-7:], ["CAL", "GAINS", "TF", "AW", "SP", "MODE", "DIR"])
        self.assertLess(self.pump.gap, 0.1, f"GUI tersendat {self.pump.gap:.3f} s")

    def test_missing_ack_shows_error(self):
        self.connect(FakePort(silent={"TF"}))
        self.win.applybtn.click()
        self.assertTrue(self.pump.until(lambda: self.win.applybtn.isEnabled(), 5))
        self.assertIn("Tidak ada ack untuk TF", self.win.note.text())
        self.assertEqual(self.win.note.property("level"), "error")
        self.assertIsNotNone(self.win.link, "satu ack hilang tidak memutus koneksi")
        self.assertLess(self.pump.gap, 0.1)

    def test_stop_preempts_running_apply(self):
        self.connect(FakePort(delay={"GAINS": 0.4, "TF": 0.4}))
        self.win.applybtn.click()
        self.pump.until(lambda: "GAINS" in self.port.verbs, 2)
        self.win.runbtn.click() if self.win.runbtn.text() == "STOP" else self.win.stop()
        self.assertTrue(self.pump.until(lambda: "STOP diterima" in self.win.note.text(), 3),
                        self.win.note.text())
        sent = [v for v in self.port.ids.values() if v not in ("HELLO", "GET")]
        self.assertEqual(sent[-2:], ["GAINS", "STOP"], sent)
        self.assertTrue(self.pump.until(lambda: self.win.applybtn.isEnabled(), 3))
        self.assertLess(self.pump.gap, 0.1)

    def test_manual_recording_writes_old_format(self):
        self.connect(FakePort())
        self.win.recbtn.click()
        self.pump.until(lambda: False, 0.5)
        self.win.recbtn.click()
        path = self.win.path
        with path.open(newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], ["seq", "t_us", "st", "md", "dr", "sp", "rpm10", "pv10", "dcnt",
                                   "u10", "v_mV", "i_mA", "fl", "session"])
        self.assertGreater(len(rows), 10)
        meta = json.loads(path.with_suffix(".json").read_text())
        self.assertEqual(meta["test_type"], "manual")
        self.assertEqual(meta["firmware"][:3], ["PDL", "1", "D2.0"])

    def test_bench_target_above_cap_refused(self):
        self.connect(FakePort())
        self.win.mode.setCurrentIndex(2)
        self.win.step.setValue(700)
        self.win.benchbtn.click()
        self.assertIn("melebihi perkiraan maksimum 600 RPM", self.win.note.text())
        self.assertIsNone(self.win.exp)
        self.win.step.setValue(580)
        self.win.benchbtn.click()
        self.assertIsNotNone(self.win.exp)
        self.assertIn("Peringatan", self.win.note.text())
        self.win.stop()

    def test_mode_fields_enabled(self):
        self.win.mode.setCurrentIndex(0)
        self.assertTrue(self.win.pwm.isEnabled())
        self.assertFalse(self.win.sp.isEnabled())
        self.assertFalse(self.win.gains[0].isEnabled())
        self.win.mode.setCurrentIndex(2)
        self.assertFalse(self.win.pwm.isEnabled())
        self.assertTrue(self.win.gains[1].isEnabled())
        self.assertFalse(self.win.gains[2].isEnabled())

    def test_stale_frames_from_before_reset_are_dropped_on_connect(self):
        # Regresi: versi lama mengosongkan antrean F saat terhubung. Tanpa itu, frame sesi
        # sebelum reset membuat GUI salah melapor "MCU memulai sesi baru" dan memutus link.
        self.connect(FakePort(stale_frames=20))
        self.pump.until(lambda: False, 0.5)
        self.assertIsNotNone(self.win.link, self.win.note.text())
        self.assertNotIn("sesi baru", self.win.note.text())

    def test_clear_signal_buttons(self):
        self.connect(FakePort())
        self.pump.until(lambda: len(self.win.trace) > 5, 2)
        live_speed, live_duty, experiment = self.win.clear_buttons
        item = self.win.compare.getPlotItem()
        self.assertEqual(experiment.pos().x(), 18, "di sebelah tombol A pyqtgraph (lebar 14 px)")
        self.assertFalse(experiment.isVisible(), "seperti tombol A: tersembunyi sampai kursor di grafik")
        item.mouseHovering = True
        item.updateButtons()
        self.assertTrue(experiment.isVisible())
        live_duty.clicked.emit(live_duty)
        self.assertEqual(len(self.win.trace), 0)
        self.assertIsNone(self.win.lines[0].getData()[0])
        self.win.compare.plot([0, 1], [0, 1], name="uji")
        experiment.clicked.emit(experiment)
        self.assertEqual(self.win.compare.getPlotItem().listDataItems(), [])
        self.assertEqual(len(self.win.compare.getPlotItem().legend.items), 0)
        self.assertTrue(self.pump.until(lambda: len(self.win.trace) > 0, 2), "telemetri tetap masuk")

    def test_spin_step_does_not_select_text(self):
        self.win.sp.stepBy(1)
        self.assertFalse(self.win.sp.lineEdit().hasSelectedText())

    def test_connect_button_matches_port_height(self):
        self.win.show()
        app.processEvents()
        self.assertEqual(self.win.connbtn.height(), self.win.port.height())

    def test_single_instance(self):
        first = single_instance()
        self.assertIsNotNone(first)
        try:
            self.assertIsNone(single_instance(), "instance kedua harus ditolak")
        finally:
            first.unlock()


if __name__ == "__main__":
    unittest.main()
