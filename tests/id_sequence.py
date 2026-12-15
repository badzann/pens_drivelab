"""Regresi urutan perintah Step ID pada experiment.py, memakai dua ulangan ID nyata (11-12-2026)."""

import csv
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from experiment import Experiment, Recorder  # noqa: E402

RUNS = [ROOT / "runs" / "20261211-144715-991618_ID.csv",
        ROOT / "runs" / "20261211-144734-597486_ID.csv"]


def main():
    sent = []

    def send(commands, on_ok):
        sent.append(commands)
        on_ok()

    with tempfile.TemporaryDirectory() as tmp:
        recorder = Recorder(Path(tmp), lambda: {})
        exp = Experiment("ID", send, recorder, mode=0, base=200, step=450, ub=50, us=150,
                         hold=6, pid=0, factor=2, tf=0.06, aw=True, limit=15.0)
        exp.begin_trial()
        t0 = None
        for path in RUNS:
            with path.open(newline="") as f:
                reader = csv.reader(f)
                next(reader)
                for r in reader:
                    row = tuple(int(v) for v in r[:13])
                    t0 = row[1] if t0 is None else t0
                    exp.advance(row, (row[1] - t0) % 2**32)
                    recorder.write(row, 0)
        recorder.close()
        assert len(exp.runs) == 2, len(exp.runs)
        one_trial = [
            [("SP", 200), ("PWM", 50)],
            [("TEST", "BEGIN", "ID")],
            [("TEST", "PHASE", 2), ("PWM", 150)],
            [("TEST", "PHASE", 3), ("PWM", 50)],
            [("TEST", "END")],
        ]
        assert sent[:5] == one_trial, sent[:5]
        assert sent[5:10] == one_trial, sent[5:10]
        # CSV kedua berakhir di TEST END sebelum poros diam, jadi ulangan ke-3 belum dimulai.
        assert len(sent) == 10, sent[10:]
        assert len(list(Path(tmp).glob("*_ID.csv"))) == 2
    print("PASS urutan perintah Step ID")


if __name__ == "__main__":
    main()
