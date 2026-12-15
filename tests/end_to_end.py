"""POSIX host fixture drives the compiled sketch through the actual GUI transport."""

import os, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from dashboard import QApplication, Dashboard, QMessageBox, open_port


def main(binary, kind):
    app = QApplication([])
    win = Dashboard()
    win.show()
    with tempfile.TemporaryDirectory() as tmp:
        win.output = Path(tmp)
        win.attach(lambda: open_port("exec:" + binary))

        def wait(fn, seconds):
            start = time.monotonic()
            while not fn() and time.monotonic() - start < seconds:
                app.processEvents()
                time.sleep(0.008)
            assert fn(), (win.note.text(), win.state.text(), win.result.toPlainText())

        wait(lambda: win.last_frame is not None, 6)
        win.limit.setValue(70)
        win.toggle_record()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as ask:
            win.start()
            ask.assert_called_once()
        wait(lambda: win.last_frame.pv10 > 5000, 3)
        win.stop()
        wait(lambda: win.last_frame.st == 0 and abs(win.last_frame.rpm10) < 300, 4)
        win.toggle_record()
        import csv, json

        first = next(win.output.glob("*.csv"))
        with first.open() as data:
            rows = list(csv.DictReader(data))
        assert rows[-1]["st"] == "0" and rows[-1]["u10"] == "0"
        assert json.loads(first.with_suffix(".json").read_text())["source"] == "fixture"
        win.mode.setCurrentIndex(2)
        win.gains[1].setValue(4)
        win.hold.setValue(3)
        win.ub.setValue(10)
        win.us.setValue(20)
        win.preset.setCurrentIndex(2)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            win.experiment(kind)
            ask.assert_not_called()
        wait(lambda: win.job is None, 100)
        assert len(list(win.output.glob("*.csv"))) == 4, (
            win.note.text(),
            win.state.text(),
        )
        if kind == "ID":
            assert win.proposal is not None, win.note.text()
            gains, mode = win.proposal
            with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                win.accept()
            assert win.proposal is not None
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                win.accept()
            win.worker.submit("status", [("GET", "STATUS")])
            wait(
                lambda: (
                    abs(float(win.link.status["kp"]) - gains[0]) < 0.0002
                    and int(win.link.status["md"]) == mode
                ),
                2,
            )
            assert win.last_frame.st == 0
        else:
            assert len(list(win.output.glob("*.metrics.json"))) == 3, win.note.text()
        print(kind, win.result.toPlainText(), flush=True)
        win.disconnect()


if __name__ == "__main__":
    main(*sys.argv[1:])
