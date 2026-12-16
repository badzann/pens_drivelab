"""Uji dashboard dengan port palsu: GUI tetap responsif, tombol sibuk, STOP, CSV, satu instance."""

import csv
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime
from unittest.mock import Mock, patch
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QWheelEvent
from PySide6.QtTest import QTest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dashboard import Dashboard, QApplication, QMessageBox, single_instance  # noqa: E402
import dashboard  # noqa: E402
from fake_port import FakePort  # noqa: E402
from gui_fixture import close_dashboard  # noqa: E402
from drivelab_probe import Sample, wrap  # noqa: E402
from test_worker import Pump, app  # noqa: E402,F401


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # calibration.json milik operator di folder proyek tidak boleh ikut terbaca.
        self.root = patch("dashboard.ROOT", Path(self.tmp.name))
        self.root.start()
        self.win = Dashboard()
        self.win.output = Path(self.tmp.name)
        self.pump = Pump()

    def tearDown(self):
        close_dashboard(self.win)
        self.root.stop()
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
        self.assertTrue(self.win.note.text().startswith("Kontrol diterapkan "), self.win.note.text())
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

    def test_stop_interrupts_lost_start_ack(self):
        self.connect(FakePort(silent={"START"}))
        self.win.runbtn.click()
        self.assertTrue(self.pump.until(lambda: "START" in self.port.verbs, 2))
        self.win.runbtn.click()
        self.assertTrue(self.pump.until(lambda: "STOP" in self.port.verbs, 2))
        controls = self.port.controls()
        self.assertEqual(controls[controls.index(["START"]):], [["START"], ["STOP"]])

    def test_start_ack_before_running_is_still_stop(self):
        self.connect(FakePort(delay={"STOP": 0.15}))
        w = self.win
        w.runbtn.click()
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.pump.until(lambda: False, 0.1)  # F masih IDLE sesudah ACK
        self.assertEqual(w.runbtn.text(), "STOP")
        self.assertFalse(w.benchbtn.isEnabled())
        w.runbtn.click()
        self.assertTrue(self.pump.until(lambda: "STOP" in self.port.verbs, 1))
        self.pump.until(lambda: False, 0.06)
        self.assertEqual(w.runbtn.text(), "STOP")
        self.assertTrue(self.pump.until(lambda: w.runbtn.text() == "START", 1))
        self.assertEqual(self.port.verbs.count("START"), 1)
        w.runbtn.click()
        self.port.state = 1
        self.assertTrue(self.pump.until(lambda: w.last_frame.st == 1 and not w.start_pending, 2))
        self.assertEqual(w.runbtn.text(), "STOP")

    def test_can_repeat_stop_after_ack_if_still_running(self):
        self.connect(FakePort())
        w = self.win
        self.port.state = 1
        self.assertTrue(self.pump.until(lambda: w.runbtn.text() == "STOP", 1))
        for n in (1, 2):
            w.runbtn.click()
            self.assertTrue(self.pump.until(lambda: not w.pending, 1))
            self.assertEqual(self.port.verbs.count("STOP"), n)

    def test_old_idle_cannot_complete_stop(self):
        self.connect(FakePort())
        w = self.win
        w.timer.stop()
        self.pump.until(lambda: not w.link.fq.empty(), 1)
        old_idle = w.link.fq.get_nowait()
        w.stop()
        self.assertTrue(self.pump.until(lambda: not w.pending, 1))
        w.on_frame(old_idle)
        w.refresh_live()
        self.assertEqual(w.runbtn.text(), "STOP")
        w.timer.start(40)
        self.assertTrue(self.pump.until(lambda: w.runbtn.text() == "START", 1))

    def test_boot_during_setup_cancels_retry_and_begin(self):
        self.connect(FakePort(silent={"GAINS"}))
        w = self.win
        w.benchbtn.click()
        self.assertTrue(self.pump.until(lambda: "GAINS" in self.port.verbs, 2))
        self.port._push("E,1,BOOT,2")
        self.assertTrue(self.pump.until(lambda: self.port.closed and w.link is None, 2))
        self.assertEqual(self.port.verbs.count("GAINS"), 1)
        self.assertNotIn("TEST", self.port.verbs)
        self.assertIsNone(w.exp)
        self.assertFalse(w.recorder.active)

    def test_failed_prerequisite_never_starts_trial(self):
        self.connect(FakePort())
        w, port = self.win, self.port
        for failure in ("reject", "silent"):
            for verb in ("CAL", "DIR", "MODE", "TF", "AW", "GAINS", "SP", "PWM"):
                with self.subTest(failure=failure, verb=verb):
                    w.mode.setCurrentIndex(0)
                    getattr(port, failure).add(verb)
                    start = len(port.controls())
                    w.benchbtn.click()
                    if failure == "reject":
                        time.sleep(0.08)  # callback Qt tertahan, worker tetap berjalan
                    self.assertTrue(self.pump.until(
                        lambda: w.exp is None and not w.pending and w.benchbtn.isEnabled(), 3))
                    getattr(port, failure).remove(verb)
                    commands = port.controls()[start:]
                    self.assertIn(verb, [c[0] for c in commands])
                    self.assertNotIn(["TEST", "BEGIN", "BENCH"], commands)
                    self.assertFalse(w.recorder.active)
                    self.assertEqual(w.table.rowCount(), 0)

    def test_suite_mode_failure_does_not_begin_next_block(self):
        self.connect(FakePort())
        w = self.win
        w.experiment("BENCH", [2, 1])
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.port.reject.add("MODE")
        start = len(self.port.controls())
        exp = w.exp
        from dashboard import TABLE
        exp.results = [{key: 1.0 for _, key, _ in TABLE}] * 3
        exp.finish_bench()
        time.sleep(0.08)
        self.assertTrue(self.pump.until(lambda: w.exp is None, 2))
        self.assertEqual(self.port.controls()[start:], [["MODE", "1"], ["ABORT"]])

    def test_end_error_no_success_or_repeat(self):
        from bench_table import RUNS, rows
        self.connect(FakePort(reject={"TEST END"}))
        w = self.win
        w.benchbtn.click()
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        exp = w.exp
        w.timer.stop()  # gunakan hanya data CSV saat replay
        for row in rows(RUNS[0]):
            exp.advance(row, row[1])
            if exp.phase and w.pending:
                self.assertTrue(self.pump.until(lambda: not w.pending, 1))
        idle = [0] * 13
        exp.advance(idle, row[1] + 20000)
        self.assertTrue(self.pump.until(lambda: w.exp is None, 2))
        self.assertEqual(len(exp.runs), 0)
        self.assertEqual(w.table.rowCount(), 0)
        self.assertFalse(list(w.output.glob("*.metrics.json")))
        self.assertEqual(self.port.controls()[-2:], [["TEST", "END"], ["ABORT"]])
        self.check_end("abort", w.note.text())

    def check_end(self, reason, message=""):
        path = self.win.path.with_suffix(".json")
        meta = json.loads(path.read_text())
        self.assertIn("end", meta)
        end = meta["end"]
        self.assertEqual(set(end), {"reason", "message", "ended_at"})
        self.assertEqual(end["reason"], reason)
        self.assertEqual(end["message"], message)
        datetime.strptime(end["ended_at"], "%Y%m%d-%H%M%S-%f")
        self.assertGreaterEqual(end["ended_at"], meta["started_at"])
        self.assertFalse(self.win.recorder.active)

    def test_completed_only_after_end_ack(self):
        from bench_table import RUNS, rows
        self.begin_replay()
        w = self.win
        path = w.path.with_suffix(".json")
        original = json.loads(path.read_text())
        self.assertNotIn("end", original)
        for row in rows(RUNS[0]):
            w.recorder.write(row, 0)
            w.exp.advance(row, row[1])
            if w.exp.phase and w.pending:
                self.assertTrue(self.pump.until(lambda: not w.pending, 1))
        # Callback ACK END belum diproses oleh Qt.
        self.assertFalse(w.recorder.active)
        self.assertEqual(json.loads(path.read_text()), original)
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.check_end("completed")
        updated = json.loads(path.read_text())
        updated.pop("end")
        self.assertEqual(updated, original)
        self.assertNotIn("end", json.loads(w.path.with_suffix(".metrics.json").read_text()))

    def test_disconnect_metadata_survives_link_down(self):
        self.begin_replay()
        w = self.win
        row = self.frame(0)
        row.epoch += 1
        w.on_frame(row)
        self.assertTrue(self.pump.until(lambda: self.port.closed and w.last_frame is None, 2))
        self.check_end("disconnected", "MCU memulai sesi baru (reset). Hubungkan kembali.")

    def test_app_closed_metadata(self):
        self.begin_replay()
        self.win.close()
        self.assertTrue(self.port.closed)
        self.check_end("app_closed")

    def check_json_failure(self, verb):
        self.begin_replay()
        w = self.win
        original = w.path.with_suffix(".json").read_bytes()

        def fail_replace(*args):
            self.assertFalse(w.recorder.active)
            raise OSError("JSON gagal")

        with patch("os.replace", side_effect=fail_replace) as replace:
            if verb == "STOP":
                w.stop()
                self.assertTrue(self.pump.until(lambda: not w.pending, 2))
                idle = self.frame(0)
                idle.received_at = w.stop_acked_at + 0.02
                w.on_frame(idle)
            elif verb == "ABORT":
                w.abort_job("uji abort")
                self.assertTrue(self.pump.until(lambda: not w.pending, 2))
            else:
                w.disconnect("uji putus")
                self.assertTrue(self.pump.until(lambda: self.port.closed and w.last_frame is None, 2))
        self.assertEqual(self.port.verbs[-1], verb)
        self.assertFalse(w.recorder.active)
        replace.assert_called_once()
        self.assertIn("JSON gagal", w.note.text())
        self.assertEqual(w.path.with_suffix(".json").read_bytes(), original)
        self.assertEqual(len(list(w.output.iterdir())), 2)

    def test_json_failure_stop(self):
        self.check_json_failure("STOP")

    def test_json_failure_abort(self):
        self.check_json_failure("ABORT")

    def test_json_failure_disconnect(self):
        self.check_json_failure("BYE")

    def test_existing_metadata_never_overwritten(self):
        self.connect(FakePort())
        old = self.win.output / "20261211-000000-000000_manual.json"
        old.write_text('{"source":"hardware"}')
        with patch("experiment.datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 11)
            with self.assertRaises(FileExistsError):
                self.win.toggle_record()
        self.assertEqual(old.read_text(), '{"source":"hardware"}')

    def test_cancelled_setup_callback_cannot_restart(self):
        self.connect(FakePort())
        w = self.win
        w.benchbtn.click()
        time.sleep(0.12)  # setup sudah dibalas, callback masih di antrean Qt
        w.stop()
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertNotIn("TEST", self.port.verbs)
        self.assertFalse(w.recorder.active)

    def begin_replay(self, kind="BENCH"):
        self.connect(FakePort())
        w = self.win
        w.timer.stop()
        w.experiment(kind)
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertTrue(w.recorder.active)

    def frame(self, flags, step=1):
        seq, stamp, epoch = self.win.clock.previous
        row = Sample([(seq + step) % 65536, (stamp + step * 20000) % 2**32,
                      int(bool(flags)), 2, 0, 200, 0, 0, 0, 0, 24000, 0, flags])
        row.epoch = epoch
        row.received_at = time.monotonic()
        return row

    def check_abort(self, reason):
        w = self.win
        self.assertIsNone(w.exp)
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertEqual(self.port.controls()[-1], ["ABORT"])
        self.assertIn(reason, w.note.text())
        self.assertFalse(w.recorder.active)
        self.assertEqual(w.table.rowCount(), 0)
        self.assertFalse(list(w.output.glob("*.metrics.json")))

    def test_no_first_phase(self):
        self.begin_replay()
        for _ in range(110):
            self.win.on_frame(self.frame(0))
        self.check_abort("fase 1")

    def test_missing_marker(self):
        self.begin_replay()
        w = self.win
        for _ in range(301):
            w.on_frame(self.frame(64))
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertEqual(w.exp.phase, 2)
        for _ in range(110):
            w.on_frame(self.frame(128))  # fase benar, bit perubahan perintah tidak ada
        self.check_abort("penanda")
        self.assertEqual(self.port.verbs.count("TEST"), 2)

    def test_unexpected_phase_after_marker(self):
        self.begin_replay("ID")
        self.win.on_frame(self.frame(64))
        self.win.on_frame(self.frame(192))
        self.check_abort("fase")

    def test_firmware_stop_after_marker(self):
        self.begin_replay()
        w = self.win
        w.on_frame(self.frame(0))  # IDLE sebelum fase 1 masih diperbolehkan
        for _ in range(301):
            w.on_frame(self.frame(64))
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        w.on_frame(self.frame(128 | 256))
        w.on_frame(self.frame(0))
        self.check_abort("Eksperimen dihentikan di firmware.")
        self.check_end("abort", "Eksperimen dihentikan di firmware.")

    def test_sequence_gap_after_valid_rollover(self):
        self.begin_replay()
        w = self.win
        w.clock.previous = (65534, 2**32 - 30000, w.link.epoch)
        w.on_frame(self.frame(64))
        w.on_frame(self.frame(64))
        self.assertEqual(len(w.exp.rows), 2)
        w.on_frame(self.frame(64, step=2))
        self.check_abort("terputus")

    def test_failed_record_open_never_begins(self):
        self.connect(FakePort())
        w = self.win
        with patch.object(w.recorder, "open", side_effect=OSError("disk penuh")):
            w.benchbtn.click()
            self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertNotIn("TEST", self.port.verbs)
        self.check_abort("disk penuh")

    def test_write_and_close_failure_still_aborts(self):
        self.begin_replay()
        w = self.win
        real_file = w.recorder.file
        w.recorder.file = Mock(wraps=real_file)
        w.recorder.file.close.side_effect = OSError("flush gagal")
        w.recorder.writer = Mock()
        w.recorder.writer.writerow.side_effect = OSError("disk penuh")
        try:
            w.on_frame(self.frame(64))
            self.check_abort("disk penuh")
            self.assertIn("flush gagal", w.note.text())
        finally:
            w.recorder.file = None
            real_file.close()

    def test_failed_close_does_not_block_disconnect(self):
        self.begin_replay()
        w = self.win
        real_file = w.recorder.file
        w.recorder.file = Mock(wraps=real_file)
        w.recorder.file.close.side_effect = OSError("flush gagal")
        try:
            w.disconnect("reset")
            self.assertTrue(self.pump.until(lambda: self.port.closed and w.last_frame is None, 2))
            self.assertFalse(w.recorder.active)
            self.assertIn("flush gagal", w.note.text())
            self.assertIn("reset", w.note.text())
        finally:
            w.recorder.file = None
            real_file.close()

    def test_manual_write_failure_keeps_stop_available(self):
        self.connect(FakePort())
        w = self.win
        w.timer.stop()
        w.toggle_record()
        w.recorder.writer = Mock()
        w.recorder.writer.writerow.side_effect = OSError("disk penuh")
        w.on_frame(self.frame(64))
        w.refresh_live()
        self.assertFalse(w.recorder.active)
        self.assertIn("disk penuh", w.note.text())
        self.assertTrue(w.runbtn.isEnabled())
        w.runbtn.click()
        self.assertTrue(self.pump.until(lambda: "STOP" in self.port.verbs, 1))

    def test_window_close_failure_still_stops_worker(self):
        self.begin_replay()
        w = self.win
        real_file = w.recorder.file
        w.recorder.file = Mock(wraps=real_file)
        w.recorder.file.close.side_effect = OSError("flush gagal")
        try:
            event = Mock()
            w.closeEvent(event)
            event.accept.assert_called_once()
            self.assertTrue(self.port.closed)
            self.assertIn("BYE", self.port.verbs)
            self.assertFalse(w.recorder.active)
        finally:
            w.recorder.file = None
            real_file.close()

    def test_manual_header_error_releases_file(self):
        self.connect(FakePort())
        w = self.win
        with patch("experiment.csv.writer") as writer:
            writer.return_value.writerow.side_effect = OSError("header gagal")
            w.recbtn.click()
        self.assertIn("header gagal", w.note.text())
        self.assertFalse(w.recorder.active)

    def test_two_stops_record_until_fresh_idle_once(self):
        self.begin_replay()
        w = self.win
        w.on_frame(self.frame(64))
        stale_idle = self.frame(0)
        with patch.object(w.recorder, "close", wraps=w.recorder.close) as close:
            w.stop()
            self.assertTrue(self.pump.until(lambda: not w.pending, 1))
            w.stop()
            self.assertTrue(self.pump.until(lambda: not w.pending, 1))
            w.on_frame(stale_idle)
            self.assertTrue(w.recorder.active)
            w.on_frame(self.frame(64))
            # Replay dipercepat bisa berada pada tick jam Windows yang sama dengan ACK.
            fresh_idle = self.frame(0)
            fresh_idle.received_at = w.stop_acked_at + 0.020
            w.on_frame(fresh_idle)
            w.on_frame(self.frame(0))
            close.assert_called_once()
        self.assertFalse(w.recorder.active)
        self.assertEqual(self.port.verbs.count("STOP"), 2)
        with w.path.open(newline="") as f:
            recorded = list(csv.DictReader(f))
        self.assertEqual([r["st"] for r in recorded[-2:]], ["1", "0"])
        self.check_end("user_stop")

    def test_two_stops_leave_manual_recording_open(self):
        self.connect(FakePort())
        w = self.win
        w.toggle_record()
        for _ in range(2):
            w.stop()
            self.assertTrue(self.pump.until(lambda: not w.stop_pending, 2))
        self.assertTrue(w.recorder.active)
        w.toggle_record()
        self.assertFalse(w.recorder.active)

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
        self.check_end("manual_stop")

    def test_benchmark_warns_only_for_used_zero_gains(self):
        self.connect(FakePort())
        w = self.win
        for mode, ki, kd, warn_i, warn_d in (
            ("PI", 0, 0, True, False),
            ("PD", 0, 0, False, True),
            ("PID", 0, 0, True, True),
            ("PID", 1, 0, False, True),
            ("PID", 0, 0.01, True, False),
            ("PID", 1, 0.01, False, False),
            ("P", 0, 0, False, False),
            ("OL", 0, 0, False, False),
        ):
            with self.subTest(mode=mode, ki=ki, kd=kd):
                w.mode.setCurrentText(mode)
                w.gains[1].setValue(ki)
                w.gains[2].setValue(kd)
                w.benchbtn.click()
                self.assertTrue(self.pump.until(lambda: not w.pending, 2))
                self.assertEqual(self.port.controls()[-1], ["TEST", "BEGIN", "BENCH"])
                note = w.note.text()
                w.stop()
                self.assertTrue(self.pump.until(lambda: not w.stop_pending, 2))
                self.assertIn("ulangan 1/3", note)
                self.assertEqual("Ki = 0" in note, warn_i, note)
                self.assertEqual("Kd = 0" in note, warn_d, note)

    def test_suite_warns_for_all_modes_and_preserves_target_warning(self):
        self.connect(FakePort())
        w = self.win
        w.gains[1].setValue(0)
        w.gains[2].setValue(0)
        w.step.setValue(580)
        with patch("dashboard.random.shuffle"):  # OL lebih dulu
            w.suitebtn.click()
        before_ack = w.note.text()
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertEqual(self.port.controls()[-1], ["TEST", "BEGIN", "BENCH"])
        gains = [c for c in self.port.controls() if c[0] == "GAINS"]
        self.assertEqual(gains, [["GAINS", "0.5000", "0.0000", "0.0000"]])
        for note in (before_ack, w.note.text()):
            self.assertIn("580 RPM", note)
            self.assertIn("Ki = 0", note)
            self.assertIn("PI/PID", note)
            self.assertIn("Kd = 0", note)
            self.assertIn("PD/PID", note)
        self.assertIn("BENCH OL", w.note.text())
        self.assertEqual(w.note.property("level"), "warn")
        self.assertTrue(w.runbtn.isEnabled())
        w.stop()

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
        with patch("dashboard.QDir.tempPath", return_value=self.tmp.name):
            first = single_instance()
            self.assertIsNotNone(first)
            try:
                self.assertIsNone(single_instance(), "instance kedua harus ditolak")
            finally:
                first.unlock()
            reopened = single_instance()
            self.assertIsNotNone(reopened)
            reopened.unlock()

    def check_limit_declined(self, button, limit):
        w = self.win
        w.limit.setValue(limit)
        before = self.port.controls()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            button.click()
            self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertEqual(self.port.controls(), before)
        ask.assert_called_once()
        self.assertEqual(ask.call_args.args[-1], QMessageBox.No)
        self.assertIn(f"{limit:g}%", ask.call_args.args[2])
        self.assertEqual(w.note.property("level"), "warn")
        self.assertFalse(w.start_pending)
        self.assertEqual(w.runbtn.text(), "START")
        self.assertIsNone(w.exp)
        self.assertFalse(w.recorder.active)
        self.assertFalse(list(w.output.iterdir()))

    def test_limit_no_cancels_entire_start(self):
        self.connect(FakePort())
        self.check_limit_declined(self.win.runbtn, 25)

    def test_limit_no_cancels_apply_at_first_increment(self):
        self.connect(FakePort())
        self.check_limit_declined(self.win.applybtn, 15.1)

    def test_limit_yes_start_order_and_repeat(self):
        self.connect(FakePort())
        w = self.win
        w.limit.setValue(25)
        expected = ["CAL", "GAINS", "TF", "AW", "SP", "MODE", "DIR", "START"]
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as ask:
            for _ in range(2):
                before = len(self.port.verbs)
                w.runbtn.click()
                self.assertTrue(self.pump.until(lambda: not w.pending, 2))
                self.assertEqual(self.port.verbs[before:], expected)
                self.assertEqual(self.port.controls()[before], ["CAL", "UMAX", "250"])
                ask.assert_called_once()
                w.runbtn.click()
                self.assertTrue(self.pump.until(lambda: w.runbtn.text() == "START", 2))
                self.assertEqual(self.port.verbs[-1], "STOP")
            w.limit.setValue(20)
            w.applybtn.click()
            self.assertTrue(self.pump.until(lambda: not w.pending, 2))
            ask.assert_called_once()
        self.check_limit_declined(w.applybtn, 25.1)
        self.check_limit_declined(w.applybtn, 25.1)

    def test_limit_reconnect_requires_new_confirmation(self):
        self.connect(FakePort())
        w = self.win
        w.limit.setValue(25)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            w.applybtn.click()
            self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertIn(["CAL", "UMAX", "250"], self.port.controls())
        w.disconnect()
        self.assertTrue(self.pump.until(lambda: self.port.closed and w.last_frame is None, 2))
        self.connect(FakePort())
        self.check_limit_declined(w.runbtn, 25)

    def running(self):
        w = self.win
        w.mode.setCurrentIndex(0)           # OL: PWM ikut terkirim
        w.pwm.setValue(10)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            w.runbtn.click()
            self.assertTrue(self.pump.until(lambda: "START" in self.port.verbs, 2))
            self.port.state = 1
            self.assertTrue(self.pump.until(lambda: w.last_frame.st == 1 and not w.start_pending, 2))
            ask.assert_not_called()

    def test_limit_default_and_running_apply_do_not_ask(self):
        self.connect(FakePort())
        w = self.win
        self.running()
        self.assertIn(["CAL", "UMAX", "150"], self.port.controls())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            w.limit.setValue(12)
            before = len(self.port.verbs)
            w.applybtn.click()
            self.assertTrue(self.pump.until(lambda: not w.pending, 2))
            ask.assert_not_called()
        # D2.1: batas duty ikut terkirim saat RUNNING, selalu sebelum PWM/SP.
        self.assertEqual(self.port.verbs[before:], ["CAL", "GAINS", "TF", "AW", "SP", "MODE", "DIR", "PWM"])
        self.assertEqual(self.port.controls()[-8], ["CAL", "UMAX", "120"])
        self.assertIn("batas 12%", w.note.text())
        w.runbtn.click()
        self.assertTrue(self.pump.until(lambda: "STOP" in self.port.verbs, 2))

    def test_running_limit_increase_confirms_without_blocking_stop(self):
        self.connect(FakePort())
        w = self.win
        self.running()
        w.limit.setValue(25)
        w.pwm.setValue(20)
        before = len(self.port.verbs)
        w.applybtn.click()
        box = w.limit_box
        self.assertIsNotNone(box, "dialog konfirmasi muncul")
        self.assertFalse(box.isModal(), "STOP harus tetap bisa ditekan")
        self.assertTrue(w.runbtn.isEnabled() and w.runbtn.text() == "STOP")
        self.pump.until(lambda: False, 0.2)
        self.assertEqual(self.port.verbs[before:], [], "belum ada perintah sebelum Yes")
        box.button(QMessageBox.Yes).click()
        self.assertTrue(self.pump.until(lambda: not w.pending and "PWM" in self.port.verbs[before:], 2))
        sent = self.port.controls()[-8:]
        self.assertEqual((sent[0], sent[-1]), (["CAL", "UMAX", "250"], ["PWM", "200"]))
        self.assertEqual(w.note.property("level"), "ok")
        self.assertIn("batas 25%", w.note.text())
        # Naik lagi ke 30%, lalu STOP saat dialog terbuka: dialog batal, batas tidak dikirim.
        w.limit.setValue(30)
        before = len(self.port.verbs)
        w.applybtn.click()
        box = w.limit_box
        self.assertIsNotNone(box)
        w.runbtn.click()
        self.assertIsNone(w.limit_box)
        box.button(QMessageBox.Yes).click()
        self.assertTrue(self.pump.until(lambda: "STOP" in self.port.verbs[before:], 2))
        self.pump.until(lambda: False, 0.2)
        self.assertEqual(self.port.verbs[before:], ["STOP"])

    def test_running_limit_no_sends_nothing(self):
        self.connect(FakePort())
        w = self.win
        self.running()
        w.limit.setValue(25)
        before = len(self.port.verbs)
        w.applybtn.click()
        w.limit_box.button(QMessageBox.No).click()
        self.pump.until(lambda: False, 0.2)
        self.assertEqual(self.port.verbs[before:], [])
        self.assertEqual(w.note.property("level"), "warn")
        self.assertIsNone(w.limit_box)

    def test_rejected_limit_explains_and_sends_nothing_else(self):
        self.connect(FakePort())
        w = self.win
        self.running()
        self.port.reject.add("CAL")
        w.limit.setValue(12)
        before = len(self.port.verbs)
        w.applybtn.click()
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertEqual(self.port.verbs[before:], ["CAL"])
        self.assertEqual(w.note.property("level"), "error")
        self.assertIn("D2.1", w.note.text())

    def test_limit_no_cancels_benchmark(self):
        self.connect(FakePort())
        self.check_limit_declined(self.win.benchbtn, 100)

    def test_limit_no_cancels_suite(self):
        self.connect(FakePort())
        self.check_limit_declined(self.win.suitebtn, 100)

    def test_limit_no_cancels_id(self):
        self.connect(FakePort())
        self.check_limit_declined(self.win.idbtn, 100)

    def test_limit_disconnect_during_question_cannot_start(self):
        self.connect(FakePort())
        w = self.win
        w.limit.setValue(25)

        def lost_link(*args):
            w.disconnect()
            return QMessageBox.Yes

        with patch.object(QMessageBox, "question", side_effect=lost_link):
            w.runbtn.click()
        self.assertFalse(w.start_pending)
        self.assertFalse(w.pending)
        self.assertNotIn("START", self.port.verbs)

    def test_limit_calibration_skips_high_umax_only(self):
        w = self.win
        with patch("dashboard.ROOT", w.output), patch.object(QMessageBox, "question") as ask:
            (w.output / "calibration.json").write_text('{"UMAX":"250","CPR":800}')
            self.connect(FakePort())
            ask.assert_not_called()
        self.assertEqual([c for c in self.port.controls() if c[0] == "CAL"], [["CAL", "CPR", "800"]])
        self.assertEqual(w.calibration, {"CPR": 800})
        self.assertEqual(w.note.property("level"), "warn")
        self.assertIn("UMAX", w.note.text())
        self.assertIn("IDLE", w.note.text())

    def test_limit_calibration_keeps_tested_umax(self):
        w = self.win
        with patch("dashboard.ROOT", w.output), patch.object(QMessageBox, "question") as ask:
            (w.output / "calibration.json").write_text('{"UMAX":150}')
            self.connect(FakePort())
            ask.assert_not_called()
        self.assertIn(["CAL", "UMAX", "150"], self.port.controls())
        self.assertEqual(w.calibration, {"UMAX": 150})
        self.assertNotEqual(w.note.property("level"), "warn")

    def test_apply_feedback_is_visible_on_every_press(self):
        w = self.win
        self.connect(FakePort(delay={"GAINS": 0.3}))
        w.mode.setCurrentIndex(1)
        w.sp.setValue(450)
        w.applybtn.click()
        self.assertEqual(w.note.text(), "Mengirim parameter kontrol…")
        self.assertTrue(self.pump.until(lambda: w.applybtn.isEnabled(), 5))
        self.assertEqual(w.note.property("level"), "ok")
        self.assertTrue(w.note.text().startswith("Kontrol diterapkan "), w.note.text())
        self.assertIn("P · CW · SP 450 RPM · batas 15%", w.note.text())
        w.applybtn.click()
        self.assertEqual(w.note.text(), "Mengirim parameter kontrol…", "tekan kedua juga terlihat")


class PwmPanelTests(unittest.TestCase):
    setUp, tearDown, connect = DashboardTests.setUp, DashboardTests.tearDown, DashboardTests.connect

    def test_pwm_caption_and_calibration_button(self):
        w = self.win
        self.assertEqual(w.zerobtn.text(), "Kalibrasi Arus")
        self.assertEqual(w.pwm_chart.getAxis("left").labelText, "PWM")
        for wave in (None, (100, 1000, 850, 1, 217)):
            w.show_pwm(wave, 0, 150)
            self.assertIn(w.pwm_text, w.pwm_chart.toolTip())
            self.assertFalse(any(isinstance(item, pg.TextItem)
                                 for item in w.pwm_chart.getViewBox().childItems()))

    def test_pan_zoom_and_return_to_live(self):
        w = self.win
        w.resize(1366, 768)
        w.show()
        self.connect(FakePort())
        self.assertTrue(self.pump.until(lambda: len(w.trace) > 10, 2))
        self.wave("W,100,1000,850,1,217", state=1, dr=0, u10=150)
        QApplication.processEvents()
        for chart in (w.speed_chart, w.duty_chart, w.pwm_chart):
            with self.subTest(chart=chart.getAxis("left").labelText):
                view, target = chart.getViewBox(), chart.viewport()
                point = chart.mapFromScene(view.mapViewToScene(view.viewRect().center()))
                before = view.viewRect()
                event = QWheelEvent(QPointF(point), QPointF(target.mapToGlobal(point)),
                                    QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                                    Qt.ScrollPhase.ScrollUpdate, False)
                QApplication.sendEvent(target, event)
                zoomed = view.viewRect()
                self.assertLess(zoomed.width(), before.width())
                self.assertAlmostEqual(zoomed.height(), before.height())
                QTest.mousePress(target, Qt.LeftButton, pos=point)
                QTest.mouseMove(target, point + QPoint(20, 0))
                QTest.mouseMove(target, point + QPoint(40, 0))
                QTest.mouseRelease(target, Qt.LeftButton, pos=point + QPoint(40, 0))
                shifted = view.viewRange()[0]
                self.assertLess(shifted[0], zoomed.left())
                if chart is w.pwm_chart:
                    self.wave("W,99,999,840,1,214", u10=160)
                else:
                    n = len(w.trace)
                    self.assertTrue(self.pump.until(lambda: len(w.trace) > n, 1))
                self.assertEqual(view.viewRange()[0], shifted)
                QTest.mouseDClick(target, Qt.LeftButton, pos=point)
                QTest.mouseRelease(target, Qt.LeftButton, pos=point)
                self.assertTrue(view.autoRangeEnabled()[0])

    def drag(self, chart, dx):
        view, target = chart.getViewBox(), chart.viewport()
        point = chart.mapFromScene(view.mapViewToScene(view.viewRect().center()))
        QTest.mousePress(target, Qt.LeftButton, pos=point)
        QTest.mouseMove(target, point + QPoint(dx // 2, 0))
        QTest.mouseMove(target, point + QPoint(dx, 0))
        QTest.mouseRelease(target, Qt.LeftButton, pos=point + QPoint(dx, 0))
        return point

    def assert_same_time(self, a, b):
        for x, y in zip(a.getViewBox().viewRange()[0], b.getViewBox().viewRange()[0]):
            self.assertAlmostEqual(x, y, places=6)

    def test_speed_and_duty_share_time_window(self):
        # Review bae5a87: menggeser satu grafik tidak boleh membuat PV dan duty dari waktu berbeda.
        w = self.win
        w.resize(1366, 768)
        w.show()
        self.connect(FakePort())
        self.assertTrue(self.pump.until(lambda: len(w.trace) > 20, 2))
        sv, dv = w.speed_chart.getViewBox(), w.duty_chart.getViewBox()
        self.drag(w.speed_chart, 60)
        self.assertFalse(dv.autoRangeEnabled()[0], "duty harus ikut berhenti mengikuti data")
        self.assert_same_time(w.speed_chart, w.duty_chart)
        n = len(w.trace)
        self.assertTrue(self.pump.until(lambda: len(w.trace) > n + 5, 1))
        self.assert_same_time(w.speed_chart, w.duty_chart)
        # Klik ganda di duty memulihkan keduanya.
        point = w.duty_chart.mapFromScene(dv.mapViewToScene(dv.viewRect().center()))
        QTest.mouseDClick(w.duty_chart.viewport(), Qt.LeftButton, pos=point)
        QTest.mouseRelease(w.duty_chart.viewport(), Qt.LeftButton, pos=point)
        self.assertTrue(sv.autoRangeEnabled()[0])
        self.assertTrue(dv.autoRangeEnabled()[0])
        self.pump.until(lambda: False, 0.12)
        self.assert_same_time(w.speed_chart, w.duty_chart)
        # Geser duty, lalu tombol A di grafik kecepatan juga memulihkan keduanya.
        self.drag(w.duty_chart, 60)
        self.assert_same_time(w.speed_chart, w.duty_chart)
        self.assertFalse(sv.autoRangeEnabled()[0])
        button = w.speed_chart.getPlotItem().autoBtn
        button.clicked.emit(button)
        self.assertTrue(sv.autoRangeEnabled()[0])
        self.assertTrue(dv.autoRangeEnabled()[0])
        w.resize(1080, 700)
        self.pump.until(lambda: False, 0.12)
        self.assert_same_time(w.speed_chart, w.duty_chart)

    def test_new_wave_cannot_reuse_stale_drive_direction(self):
        p = FakePort()
        p.state, p.u10 = 1, 1000
        self.connect(p)
        p._frame_f = lambda: None
        w = self.win
        self.assertTrue(self.pump.until(lambda: time.monotonic() - w.last_rx > 1.05, 1.6))
        p._push("W,0,0,0,0,0")
        self.assertTrue(self.pump.until(lambda: w.link.wave is not None, 0.4))
        self.pump.until(lambda: False, 0.1)
        self.assertIn("Belum ada data PWM", w.pwm_text)
        p._push("F,10,200000,0,2,0,0,0,0,0,0,24000,0,8")
        self.assertTrue(self.pump.until(lambda: "ke motor 0%" in w.pwm_text, 0.4))

    def test_zoomed_out_view_follows_when_data_reaches_right_edge(self):
        # Review bae5a87: zoom-out yang tepi kanannya melewati "sekarang" ikut data lagi
        # begitu data sampai ke tepi itu, tidak menunggu 30 s riwayat.
        w = self.win
        w.resize(1366, 768)
        w.show()
        self.connect(FakePort())
        self.assertTrue(self.pump.until(lambda: len(w.trace) > 20, 2))
        chart = w.speed_chart
        view, target = chart.getViewBox(), chart.viewport()
        point = chart.mapFromScene(view.mapViewToScene(view.viewRect().center()))
        event = QWheelEvent(QPointF(point), QPointF(target.mapToGlobal(point)),
                            QPoint(), QPoint(0, -240), Qt.NoButton, Qt.NoModifier,
                            Qt.ScrollPhase.ScrollUpdate, False)
        QApplication.sendEvent(target, event)
        self.assertFalse(view.autoRangeEnabled()[0])
        self.assertGreater(view.viewRect().right(), w.trace[-1][0])
        self.assertTrue(self.pump.until(lambda: view.autoRangeEnabled()[0], 3))
        self.assertTrue(w.duty_chart.getViewBox().autoRangeEnabled()[0])

    def test_chart_help_on_axes_not_plot_area(self):
        # Review bae5a87: petunjuk tidak boleh menutupi kurva saat kursor diam di grafik.
        w = self.win
        for chart in (w.speed_chart, w.duty_chart, w.compare):
            self.assertEqual(chart.toolTip(), "")
            self.assertIn(dashboard.CHART_TIP, chart.getAxis("bottom").toolTip())
        self.assertIn(dashboard.DUTY_TIP, w.duty_chart.getAxis("left").toolTip())

    def test_layout_speed_on_top_duty_left_pwm_right(self):
        w = self.win
        w.resize(1366, 768)
        w.show()
        self.pump.until(lambda: False, 0.2)
        speed, duty, pwm = (c.mapTo(w, c.rect().topLeft()) for c in (w.speed_chart, w.duty_chart, w.pwm_chart))
        self.assertLess(speed.y(), duty.y())
        self.assertEqual(duty.y(), pwm.y())
        self.assertLess(duty.x(), pwm.x())
        self.assertGreater(w.speed_chart.width(), w.duty_chart.width() + w.pwm_chart.width())

    def test_pwm_wave_uses_measured_period(self):
        w = self.win
        self.connect(FakePort())
        self.assertIn("Belum ada data PWM", w.pwm_text)
        self.port.state, self.port.u10 = 1, 850              # CW 85%: pin = 255 − duty
        self.port._push("W,100,1000,150,0,38")
        self.assertTrue(self.pump.until(lambda: "ke motor 85.0%" in w.pwm_text, 2), w.pwm_text)
        self.assertIn("1000 Hz", w.pwm_text)
        x, y = w.pwm_curve.getData()
        self.assertAlmostEqual(x[-1], 3.0)                      # tiga periode, sumbu dalam ms
        self.assertEqual(list(y[:4]), [1, 1, 0, 0])
        self.assertAlmostEqual(x[1], 0.15)                      # high 150 µs
        self.assertIn("T 1.000 ms", w.pwm_text)
        self.assertIn("duty pin 15.0%", w.pwm_text)
        self.assertIn("ke motor 85.0%", w.pwm_text)             # CW: level pin dibalik
        self.port.dr, self.port.u10 = 1, 1000                # CCW 100%: pin HIGH terus
        self.port._push("W,0,0,0,1,255")
        self.assertTrue(self.pump.until(lambda: "ke motor 100%" in w.pwm_text, 2), w.pwm_text)
        self.assertIn("diam", w.pwm_text)
        self.assertIn("HIGH", w.pwm_text)
        self.assertIn("ke motor 100%", w.pwm_text)
        x, y = w.pwm_curve.getData()
        self.assertEqual(set(y), {1})
        w.disconnect()
        self.assertTrue(self.pump.until(lambda: "Belum ada data PWM" in w.pwm_text, 2))


    def wave(self, frame, **f):
        for k, v in f.items():
            setattr(self.port, k, v)
        self.port._push(frame)
        wave, w = tuple(int(x) for x in frame.split(",")[1:]), self.win
        self.assertTrue(self.pump.until(
            lambda: w.link.wave == wave and w.last_frame.u10 == self.port.u10
            and w.last_frame.dr == self.port.dr, 2), w.pwm_text)
        self.pump.until(lambda: False, 0.1)                   # frame F berikutnya menggambar ulang
        return w.pwm_text

    def test_stopped_drive_with_active_pin_is_unknown(self):
        # Review Codex f21bfa0 #1: duty 8 bit sudah 0 tetapi W lama masih menunjukkan pin aktif.
        w = self.win
        for dr in (0, 1):
            w.show_pwm((100, 1000, 20, 0, 5), dr, 0)
            self.assertIn("ke motor ?", w.pwm_text, dr)
        w.show_pwm((0, 0, 0, 0, 0), 0, 0)
        self.assertIn("ke motor 0%", w.pwm_text)

    def test_mismatch_threshold_is_exact_two_points(self):
        # Review Codex f21bfa0 #2: CW, pin 87,8% → motor 12,2%. Selisih tepat 2 poin tidak "?".
        w = self.win
        for u10, unknown in ((103, False), (102, False), (101, True)):
            w.show_pwm((100, 1000, 878, 1, 224), 0, u10)
            self.assertEqual("?" in w.pwm_text, unknown, (u10, w.pwm_text))
        w.show_pwm((100, 1000, 878, 1, 224), 0, 102)
        self.assertIn("ke motor 12.2%", w.pwm_text)

    def test_stale_wave_cleared_without_new_frames(self):
        # Review Codex f21bfa0 #4: W berumur > 1 s dihapus walau F juga berhenti.
        self.connect(FakePort())
        w = self.win
        self.wave("W,100,1000,850,1,217", state=1, dr=0, u10=150)
        self.assertIn("1000 Hz", w.pwm_text)
        self.port._frame_f = lambda: None                     # F berhenti, koneksi belum putus
        start = time.monotonic()
        self.assertTrue(self.pump.until(lambda: "Belum ada data PWM" in w.pwm_text, 1.8), w.pwm_text)
        self.assertLess(time.monotonic() - start, 1.8)
        self.assertIsNotNone(w.link, "harus terhapus karena umur W, bukan karena putus")

    def test_motor_duty_follows_actual_drive_state(self):
        self.connect(FakePort())
        # IDLE CW: DIR LOW, PWM 0 → pin LOW terus dan motor diam (temuan lab 16-12).
        text = self.wave("W,0,0,0,0,0", state=0, dr=0, u10=0)
        self.assertIn("ke motor 0%", text)
        # CW 100%: DIR HIGH, PWM 0 → pin LOW terus tetapi motor penuh.
        self.assertIn("ke motor 100%", self.wave("W,0,0,0,0,0", state=1, dr=0, u10=1000))
        # CCW 30%: pin = duty.
        self.assertIn("ke motor 30.0%", self.wave("W,100,1000,300,0,77", dr=1, u10=300))
        # W (rata-rata 100 ms) tidak cocok dengan duty F terbaru, misalnya saat ramp: jangan menebak.
        text = self.wave("W,100,1000,150,0,38", dr=0, u10=500)
        self.assertIn("ke motor ?", text)
        self.assertIn("duty pin 15.0%", text)


class CurrentZeroTests(unittest.TestCase):
    setUp, tearDown, connect = DashboardTests.setUp, DashboardTests.tearDown, DashboardTests.connect

    def calfile(self):
        return Path(self.tmp.name) / "calibration.json"

    def test_zero_offset_is_measured_sent_and_saved(self):
        w = self.win
        self.calfile().write_text('{"ESIGN": 1}')
        port = FakePort()
        port.i_mA = -193
        self.connect(port)
        self.assertTrue(w.zerobtn.isEnabled())
        w.zerobtn.click()
        self.assertFalse(w.zerobtn.isEnabled(), "tombol sibuk selama pengukuran")
        self.assertTrue(self.pump.until(lambda: w.zerobtn.isEnabled() and not w.pending, 5), w.note.text())
        # 1640,32 mV + (−193 mA × 122,1 mV/A) = 1616,75 mV
        self.assertIn(["CAL", "IOFF", "1616.75"], port.controls())
        self.assertEqual(json.loads(self.calfile().read_text()), {"ESIGN": 1, "IOFF": 1616.75})
        self.assertEqual(w.calibration["IOFF"], 1616.75)
        self.assertEqual(w.note.property("level"), "ok")
        self.assertIn("1616.75", w.note.text())
        self.assertEqual(w.zerobtn.text(), "Kalibrasi Arus", "label kembali normal")

    def test_zero_uses_existing_calibration(self):
        w = self.win
        self.calfile().write_text('{"IOFF": 1600, "ISENS": 66}')
        port = FakePort()
        port.i_mA = 100
        self.connect(port)
        w.zerobtn.click()
        self.assertTrue(self.pump.until(lambda: w.zerobtn.isEnabled() and not w.pending, 5), w.note.text())
        self.assertIn(["CAL", "IOFF", "1606.60"], port.controls())   # 1600 + 0,1 A × 66 mV/A
        self.assertEqual(json.loads(self.calfile().read_text())["IOFF"], 1606.6)

    def test_zero_aborts_when_motor_runs(self):
        w = self.win
        port = FakePort()
        self.connect(port)
        w.zerobtn.click()
        port.state = 1
        self.assertTrue(self.pump.until(lambda: w.zerobtn.isEnabled(), 5), w.note.text())
        self.assertEqual(w.note.property("level"), "error")
        self.assertNotIn("IOFF", [c[1] for c in port.controls() if c[0] == "CAL"])
        self.assertFalse(self.calfile().exists())

    def test_zero_released_on_disconnect(self):
        w = self.win
        self.connect(FakePort())
        w.zerobtn.click()
        w.disconnect()
        self.assertTrue(self.pump.until(lambda: w.link is None and w.zero_samples is None, 2))
        self.assertEqual(w.zerobtn.text(), "Kalibrasi Arus")

    def test_zero_requires_idle(self):
        w = self.win
        port = FakePort()
        port.state = 1
        self.connect(port)
        w.zerobtn.click()
        self.assertIn("IDLE", w.note.text())
        self.assertTrue(w.zerobtn.isEnabled())


class LocalStopTests(unittest.TestCase):
    setUp, tearDown, connect = DashboardTests.setUp, DashboardTests.tearDown, DashboardTests.connect

    def stop_during_setup(self, button):
        self.connect(FakePort(delay={"GAINS": 0.18}))
        w = self.win
        button.click()
        self.assertTrue(self.pump.until(lambda: "GAINS" in self.port.verbs, 2))
        self.port._push("E,9,STOP,L")
        self.assertTrue(self.pump.until(lambda: not w.pending and not w.stop_pending, 3))
        self.assertNotIn("START", self.port.verbs)
        self.assertNotIn("TEST", self.port.verbs)
        self.assertEqual(self.port.verbs[-1], "STOP")
        self.assertIsNone(w.exp)
        self.assertFalse(w.start_pending or w.recorder.active)
        self.assertFalse(list(w.output.iterdir()))
        self.assertIn("tombol lokal", w.note.text())

    def test_local_stop_during_start_needs_new_click(self):
        self.stop_during_setup(self.win.runbtn)
        self.port.delay.clear()
        self.win.runbtn.click()
        self.assertTrue(self.pump.until(lambda: "START" in self.port.verbs, 2))
        self.assertEqual(self.port.verbs.count("START"), 1)

    def test_local_stop_during_benchmark_setup(self):
        self.stop_during_setup(self.win.benchbtn)

    def test_local_stop_before_queued_ack_cannot_begin(self):
        self.connect(FakePort())
        w = self.win
        w.timer.stop()
        w.idbtn.click()
        # ACK setup sudah masuk, callback Qt belum dijalankan.
        deadline = time.monotonic() + 2
        while "AW" not in self.port.verbs and time.monotonic() < deadline:
            time.sleep(0.002)
        self.assertIn("AW", self.port.verbs)
        w.link._dispatch(wrap("E,3,STOP,L").rstrip())
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertNotIn("TEST", self.port.verbs)
        self.assertIsNone(w.exp)
        self.assertFalse(list(w.output.iterdir()))

    def test_local_stop_between_trials_cancels_continuation(self):
        DashboardTests.begin_replay(self)
        w = self.win
        w.recorder.close("completed")
        w.exp.phase, w.exp.acked = 0, True
        while not w.link.fq.empty():
            w.link.fq.get_nowait()
        w.link._dispatch(wrap("E,4,STOP,L").rstrip())
        w.link.fq.put(DashboardTests.frame(self, 0))
        w.poll()
        self.assertTrue(self.pump.until(lambda: not w.pending, 2))
        self.assertIsNone(w.exp)
        self.assertIsNotNone(w.link)
        self.assertEqual(self.port.verbs[-1], "STOP")
        self.assertEqual(self.port.verbs.count("TEST"), 1)

    def test_local_stop_during_experiment_records_event_before_abort(self):
        DashboardTests.begin_replay(self)
        w = self.win
        w.on_frame(DashboardTests.frame(self, 64))
        while not w.link.fq.empty():
            w.link.fq.get_nowait()
        w.link._dispatch(wrap("E,5,STOP,L").rstrip())
        w.link.fq.put(DashboardTests.frame(self, 0))
        w.poll()
        self.assertIsNone(w.exp)
        meta = json.loads(w.recorder.path.with_suffix(".json").read_text())
        self.assertEqual(meta["end"]["reason"], "abort")
        self.assertEqual([e["payload"] for e in meta["events"]], ["E,5,STOP,L"])

    def test_local_stop_invalidates_running_confirmation(self):
        self.connect(FakePort())
        w = self.win
        self.port.state = 1
        self.assertTrue(self.pump.until(lambda: w.last_frame.st == 1, 2))
        w.limit.setValue(25)
        w.applybtn.click()
        self.assertIsNotNone(w.limit_box)
        self.port._push("E,6,STOP,L")
        self.port.state = 0
        self.assertTrue(self.pump.until(lambda: "tombol lokal" in w.note.text(), 2))
        self.assertIsNone(w.limit_box)
        self.assertEqual(w.confirmed_umax, 150)

    def test_local_stop_invalidates_idle_dialog_even_after_stop_ack(self):
        self.connect(FakePort())
        w = self.win
        w.limit.setValue(25)
        observed = []

        def delayed_yes(*args):
            self.port._push("E,8,STOP,L")
            observed.append(self.pump.until(lambda: "STOP" in self.port.verbs and not w.stop_pending, 2))
            return QMessageBox.Yes

        with patch.object(QMessageBox, "question", side_effect=delayed_yes):
            w.runbtn.click()
        self.assertEqual(observed, [True])
        self.assertEqual(w.confirmed_umax, 150)
        self.assertFalse(w.start_pending or w.pending)
        self.assertEqual(self.port.verbs[2:], ["STOP"])

    def test_local_stop_event_is_shown_and_recorded(self):
        w = self.win
        port = FakePort()
        self.connect(port)
        w.recbtn.click()
        port.state = 1
        self.assertTrue(self.pump.until(lambda: w.last_frame.st == 1, 2))
        port._push("E,7,STOP,L")
        self.assertTrue(self.pump.until(lambda: "tombol lokal" in w.note.text(), 2), w.note.text())
        self.assertEqual(w.note.property("level"), "warn")
        port.state = 0
        self.assertTrue(self.pump.until(lambda: not w.stop_pending, 2))
        self.assertTrue(w.recorder.active)
        w.recbtn.click()
        meta = json.loads(w.recorder.path.with_suffix(".json").read_text())
        self.assertEqual([e["payload"] for e in meta["events"]], ["E,7,STOP,L"])
        self.assertIsInstance(meta["events"][0]["t_s"], float)

    def test_other_events_and_old_events_are_ignored(self):
        w = self.win
        port = FakePort()
        port._push("E,1,STOP,L")                 # sebelum koneksi selesai: bukan sesi ini
        self.connect(port)
        port._push("E,2,PARAM,L")
        self.pump.until(lambda: False, 0.3)
        self.assertNotIn("tombol lokal", w.note.text())


def ports(*items):
    return [Mock(device=d, vid=v, description=d) for d, v in items]


class PortDetectionTests(unittest.TestCase):
    BT, DUE = ("COM5", None), ("COM11", 0x2341)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.found = ports(self.BT)
        self.patch = patch("dashboard.comports", lambda: self.found)
        self.patch.start()
        self.root = patch("dashboard.ROOT", Path(self.tmp.name))
        self.root.start()
        self.win = Dashboard()
        self.win.output = Path(self.tmp.name)

    def tearDown(self):
        close_dashboard(self.win)
        self.root.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def items(self):
        return [self.win.port.itemText(i) for i in range(self.win.port.count())]

    def test_list_follows_plugged_and_unplugged_ports(self):
        w = self.win
        self.assertTrue(w.port_timer.isActive(), "deteksi port berjalan selama aplikasi terbuka")
        self.assertEqual((self.items(), w.port.currentText()), (["COM5"], "COM5"))
        self.found = ports(self.BT, self.DUE)
        w.refresh_ports()
        self.assertEqual((self.items(), w.port.currentText()), (["COM11", "COM5"], "COM11"))
        self.found = ports(self.BT)
        w.refresh_ports()
        self.assertEqual((self.items(), w.port.currentText()), (["COM5"], "COM5"))
        self.found = []
        w.refresh_ports()
        self.assertEqual((self.items(), w.port.currentText()), ([], ""))

    def test_typed_port_is_kept(self):
        w = self.win
        w.port.setCurrentText("COM20")
        self.found = ports(self.BT, ("COM7", None))
        w.refresh_ports()
        self.assertEqual((self.items(), w.port.currentText()), (["COM5", "COM7"], "COM20"))

    def test_list_is_frozen_while_connected(self):
        w = self.win
        w.attach(lambda: FakePort())
        self.assertTrue(Pump().until(lambda: w.last_frame is not None, 6), w.note.text())
        self.found = ports(self.DUE)
        w.refresh_ports()
        self.assertEqual(self.items(), ["COM5"])
        w.disconnect()
        w.refresh_ports()
        self.assertEqual((self.items(), w.port.currentText()), (["COM11"], "COM11"))


class ReplayTests(unittest.TestCase):
    setUp, tearDown, connect = DashboardTests.setUp, DashboardTests.tearDown, DashboardTests.connect

    def drop(self, *paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        graph = self.win.speed_chart.viewport()
        point = QPointF(graph.mapTo(self.win, graph.rect().center()))
        for kind in (QDragEnterEvent, QDragMoveEvent, QDropEvent):
            event = kind(point, Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(self.win.windowHandle(), event)
            if not event.isAccepted():
                return False
            self.assertEqual(event.dropAction(), Qt.CopyAction)
        return True

    def recording(self):
        path = Path(self.tmp.name) / "motor uji.CSV"
        path.write_text("seq,t_us,st,md,dr,sp,rpm10,pv10,dcnt,u10,v_mV,i_mA,fl,session\n"
                        "65535,4294957296,1,2,1,450,-4490,4490,-120,224,24200,-8,8,0\n"
                        "0,10000,1,2,1,450,-4500,4500,-120,225,24100,12,40,0\n"
                        "100,2010000,0,2,1,0,0,0,0,0,24000,6,8,0\n", encoding="utf-8-sig")
        return path

    def test_drop_only_replay_and_missing_frames(self):
        w = self.win
        w.show()
        path = self.recording()
        before = path.read_bytes()
        self.assertEqual(w.tabs.count(), 2)
        self.assertFalse(self.drop(path, path))
        self.assertFalse(self.drop(path.with_suffix(".json")))
        with patch.object(w.worker, "submit") as send, patch.object(w.worker, "open") as serial:
            self.assertTrue(self.drop(path))
            self.assertTrue(self.pump.until(lambda: w.tabs.count() == 3, 2), w.note.text())
            page = w.tabs.currentWidget()
            self.assertEqual(w.tabs.tabText(w.tabs.currentIndex()), "Replay")
            self.assertTrue(page.timer.isActive())
            self.assertTrue(self.pump.until(lambda: page.slider.value() > 0, 1))
            page.play.click()
            self.assertFalse(page.timer.isActive())
            self.assertEqual(page.slider.maximum(), 2020)
            page.slider.setValue(20)
            self.assertIn("STOPPING", page.state.text())
            self.assertIn("-450.0", page.values.text())
            page.slider.setValue(500)
            self.assertIn("Data hilang", page.state.text())
            self.assertNotIn("450", page.values.text())
            self.assertTrue(dashboard.np.isnan(page.pv.yData).any())
            for index in (0, 1, 2):
                page.measure.setCurrentIndex(index)
                self.assertTrue(dashboard.np.isnan(page.curve.yData).any())
            self.assertEqual(page.curve.yData[1], 12)
            page.slider.setValue(2020)
            self.assertIn("IDLE", page.state.text())
            page.play.click()
            self.assertTrue(page.timer.isActive())
            self.assertLess(page.slider.value(), 20)
            w.tabs.setCurrentIndex(0)
            self.assertFalse(page.timer.isActive())
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(w.runbtn.isEnabled())
            self.assertFalse(w.trace)
            serial.assert_not_called()
            send.assert_not_called()

    def test_legacy_replay_and_end(self):
        w = self.win
        w.show()
        path = self.recording()
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        path.write_text("\n".join(line.rsplit(",", 1)[0] for line in lines))
        self.assertTrue(self.drop(path))
        self.assertTrue(self.pump.until(lambda: w.replay is not None, 2))
        page = w.replay
        page.rate.setCurrentIndex(4)
        self.assertTrue(self.pump.until(lambda: not page.timer.isActive(), 2))
        self.assertEqual(page.slider.value(), page.slider.maximum())
        self.assertIn("IDLE", page.state.text())
        self.assertEqual(page.speed.viewRange()[0], page.signal.viewRange()[0])

    def test_connection_cancels_loading(self):
        w = self.win
        w.show()
        self.assertTrue(self.drop(self.recording()))
        self.connect(FakePort())
        self.assertEqual(w.tabs.count(), 2)
        self.assertIsNone(w.replay)
        self.assertTrue(w.runbtn.isEnabled())

    def test_drop_invalid_and_replace(self):
        w = self.win
        w.show()
        bad = Path(self.tmp.name) / "salah.csv"
        bad.write_text("x,y\n1,2\n")
        self.drop(bad)
        self.assertTrue(self.pump.until(lambda: w.note.property("level") == "error", 1))
        self.assertEqual(w.tabs.count(), 2)
        self.assertTrue(self.drop(self.recording()))
        self.assertTrue(self.pump.until(lambda: w.tabs.count() == 3, 2))
        data = next((Path(__file__).parent / "data").glob("*_BENCH.csv"))
        self.assertTrue(self.drop(data))
        self.assertTrue(self.pump.until(lambda: w.replay.slider.maximum() > 10000, 2))
        self.assertEqual(w.tabs.count(), 3)
        self.connect(FakePort())
        self.assertEqual(w.tabs.count(), 2)
        self.assertFalse(self.drop(data))
        self.assertTrue(w.runbtn.isEnabled())


if __name__ == "__main__":
    unittest.main()
