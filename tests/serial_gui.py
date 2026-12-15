"""Exercise pyserial and the GUI on a POSIX pseudo-terminal, using the host sketch."""

import os
import pty
import subprocess
import sys
import tempfile
import time
import tty
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from dashboard import QApplication, Dashboard


def main(binary):
    app = QApplication([])
    master, slave = pty.openpty()
    tty.setraw(slave)
    proc = subprocess.Popen([binary], stdin=master, stdout=master)
    win = Dashboard()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            win.output = Path(tmp)
            win.port.setCurrentText(os.ttyname(slave))
            win.connect_port()

            def wait(test):
                until = time.monotonic() + 5
                while not test() and time.monotonic() < until:
                    app.processEvents()
                    time.sleep(0.01)
                assert test(), win.note.text()

            wait(lambda: win.last_frame is not None)
            win.toggle_record()
            win.start()
            wait(lambda: win.last_frame.rpm10 > 4500)
            win.direction.setCurrentIndex(1)
            win.apply()
            wait(lambda: win.last_frame.rpm10 < -4500 and win.last_frame.pv10 > 4500)
            win.stop()
            wait(lambda: win.last_frame.st == 0 and not win.last_frame.u10)
            win.toggle_record()
            assert win.path.stat().st_size > 1000
            print("PASS pyserial PTY → Qt → DIR/START/reverse/STOP/IDLE → CSV")
    finally:
        win.disconnect()
        proc.terminate()
        proc.wait()
        os.close(master)
        os.close(slave)


if __name__ == "__main__":
    main(sys.argv[1])
