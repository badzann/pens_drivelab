"""Uji lapisan I/O: ack telat atau hilang tidak boleh membekukan thread GUI."""

import os
import sys
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from serial_worker import SerialWorker  # noqa: E402
from fake_port import FakePort  # noqa: E402

app = QApplication.instance() or QApplication([])


class Pump:
    """Menjalankan event loop GUI sambil mencatat jeda terpanjang antar tick timer 10 ms."""

    def __init__(self):
        self.last = time.monotonic()
        self.gap = 0.0
        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)
        self.timer.start(10)

    def _tick(self):
        now = time.monotonic()
        self.gap = max(self.gap, now - self.last)
        self.last = now

    def until(self, test, seconds):
        end = time.monotonic() + seconds
        while not test() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.002)
        return test()


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = SerialWorker()
        self.results, self.down, self.up = {}, [], []
        self.worker.done.connect(lambda tag, ok, msg, failure: self.results.__setitem__(tag, (ok, msg)))
        self.worker.linkDown.connect(self.down.append)
        self.worker.linkUp.connect(self.up.append)
        self.pump = Pump()

    def tearDown(self):
        self.worker.shutdown()

    def connect(self, port):
        self.worker.open(lambda: port, {})
        self.assertTrue(self.pump.until(lambda: self.up or self.down, 5), "open tidak selesai")
        self.assertTrue(self.up, self.down)
        self.pump.gap = 0

    def test_slow_ack_keeps_gui_responsive(self):
        port = FakePort(delay={"SP": 0.4})
        self.connect(port)
        start = time.monotonic()
        self.worker.submit("apply", [("SP", 100), ("SP", 200), ("SP", 300)])
        self.assertTrue(self.pump.until(lambda: "apply" in self.results, 5))
        self.assertEqual(self.results["apply"], (True, ""))
        self.assertGreater(time.monotonic() - start, 1.0)
        self.assertLess(self.pump.gap, 0.1, f"GUI tersendat {self.pump.gap:.3f} s")

    def test_missing_ack_reports_error_without_freezing(self):
        port = FakePort(silent={"GAINS"})
        self.connect(port)
        self.worker.submit("gains", [("GAINS", "1", "0", "0"), ("MODE", 1)])
        self.assertTrue(self.pump.until(lambda: "gains" in self.results, 5))
        ok, message = self.results["gains"]
        self.assertFalse(ok)
        self.assertIn("Tidak ada ack untuk GAINS", message)
        self.assertNotIn("MODE", port.verbs, "batch harus berhenti di perintah yang gagal")
        self.assertLess(self.pump.gap, 0.1)

    def test_stop_jumps_queue_and_cancels_batch(self):
        port = FakePort(delay={"SP": 0.4})
        self.connect(port)
        self.worker.submit("apply", [("SP", 1), ("SP", 2), ("SP", 3), ("MODE", 2)])
        self.worker.submit("later", [("DIR", 1)])
        self.pump.until(lambda: "SP" in port.verbs, 2)
        self.worker.stop()
        self.assertTrue(self.pump.until(lambda: "stop" in self.results, 3))
        self.assertEqual(self.results["stop"], (True, ""))
        self.assertEqual(self.results["later"], (False, "Dibatalkan oleh STOP."))
        self.assertTrue(self.pump.until(lambda: "apply" in self.results, 3))
        self.assertFalse(self.results["apply"][0])
        sent = [v for v in port.ids.values() if v not in ("HELLO", "GET")]
        self.assertEqual(sent[:2], ["SP", "STOP"], sent)
        self.assertNotIn("MODE", sent)
        self.assertNotIn("DIR", sent)
        self.assertLess(self.pump.gap, 0.1)

    def test_stop_cancels_start_before_write(self):
        port = FakePort(silent={"SP"})
        self.connect(port)
        self.worker.submit("start", [("SP", 200), ("START",)])
        self.worker.submit("begin", [("TEST", "BEGIN", "BENCH")])
        self.assertTrue(self.pump.until(lambda: "SP" in port.verbs, 1))
        self.worker.stop()
        self.assertTrue(self.pump.until(lambda: "stop" in self.results, 2))
        self.assertEqual(port.controls()[2:], [["SP", "200"], ["STOP"]])

    def test_local_stop_interrupts_ack_without_gui_poll(self):
        port = FakePort(silent={"GAINS"})
        self.connect(port)
        self.worker.submit("start", [("GAINS", 1, 0, 0), ("START",)])
        self.worker.submit("bench", [("TEST", "BEGIN", "BENCH")])
        self.assertTrue(self.pump.until(lambda: "GAINS" in port.verbs, 1))
        port._push("E,9,STOP,L")
        self.assertTrue(self.pump.until(lambda: "bench" in self.results, 2))
        self.assertFalse(self.results["start"][0])
        self.assertFalse(self.results["bench"][0])
        self.assertEqual(port.verbs[2:], ["GAINS"])

    def test_cancel_at_locked_write(self):
        port = FakePort()
        self.connect(port)
        link = self.worker.link
        cid = link.next_id
        with link.lock:
            self.worker.submit("start", [("START",)])
            self.assertTrue(self.pump.until(lambda: link.next_id != cid, 1))
            self.worker.stop()
        self.assertTrue(self.pump.until(lambda: "stop" in self.results, 1))
        self.assertEqual(port.controls()[2:], [["STOP"]])

    def test_close_interrupts_pending_command(self):
        port = FakePort(silent={"START"})
        self.connect(port)
        self.worker.submit("start", [("START",)])
        self.assertTrue(self.pump.until(lambda: "START" in port.verbs, 1))
        self.worker.close("reset")
        self.assertTrue(self.pump.until(lambda: self.down, 2))
        self.assertEqual(port.controls()[2:], [["START"], ["BYE"]])

    def test_heartbeat_during_missing_ack(self):
        port = FakePort(silent={"GAINS"})
        self.connect(port)
        self.worker.submit("setup", [("GAINS", 0.5, 0, 0)])
        self.assertTrue(self.pump.until(lambda: "setup" in self.results, 2))
        self.assertGreaterEqual(sum(raw.startswith(b"$H,") for raw in port.frames), 2)

    def test_ack_before_cancel_is_not_discarded(self):
        port = FakePort(silent={"SP"})
        self.connect(port)
        link = self.worker.link
        cid = link.next_id
        self.worker.submit("apply", [("SP", 200)])
        self.assertTrue(self.pump.until(lambda: "SP" in port.verbs, 1))
        with link.ack_cv:  # kedua kejadian sudah ada ketika worker bangun
            link.acks[cid] = (0, "")
            self.worker.stop()
        self.assertTrue(self.pump.until(lambda: "stop" in self.results, 2))
        self.assertEqual(self.results["apply"], (True, ""))
        self.assertEqual(port.controls()[2:], [["SP", "200"], ["STOP"]])

    def test_timeout_reports_verb_separately(self):
        port = FakePort(silent={"START"})
        self.connect(port)
        received = []
        self.worker.done.connect(lambda *args: received.append(args))
        self.worker.submit("start", [("START",)])
        self.assertTrue(self.pump.until(lambda: received, 2))
        self.assertEqual(received[0][3:], (("timeout", "START"),))

    def test_second_close_after_boot_does_not_repeat_link_down(self):
        port = FakePort(silent={"SP"})
        self.connect(port)
        self.worker.submit("apply", [("SP", 200)])
        self.assertTrue(self.pump.until(lambda: "SP" in port.verbs, 1))
        port._push("E,1,BOOT,2")
        self.assertTrue(self.pump.until(lambda: self.down, 2))
        self.worker.close("reset via Timeline")
        self.worker.submit("barrier", [("SP", 200)])
        self.assertTrue(self.pump.until(lambda: "barrier" in self.results, 1))
        self.assertEqual(len(self.down), 1)

    def test_stop_without_ack_drops_link(self):
        port = FakePort(silent={"STOP"})
        self.connect(port)
        self.worker.stop()
        self.assertTrue(self.pump.until(lambda: self.down, 5))
        self.assertIn("24 V", self.down[-1])
        self.assertFalse(self.results["stop"][0])
        self.assertIsNone(self.worker.link)
        self.assertLess(self.pump.gap, 0.1)

    def test_wrong_firmware_refused(self):
        self.worker.open(lambda: FakePort(ident="I,PDL,1,D1.0,1,0,800,3500,4000,20"), {})
        self.assertTrue(self.pump.until(lambda: self.down, 5))
        self.assertIn("D2.1", self.down[-1])
        self.assertIsNone(self.worker.link)

    def test_firmware_d21_accepted(self):
        self.worker.open(lambda: FakePort(ident="I,PDL,1,D2.1,1,0,800,3500,4000,20"), {})
        self.assertTrue(self.pump.until(lambda: self.worker.link is not None, 5), self.down)


if __name__ == "__main__":
    unittest.main()
