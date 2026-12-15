"""Regresi tabel metrik Benchmark: ulangan yang selesai harus langsung tampil di tabel.

Memutar ulang dua CSV BENCH nyata (11-12-2026, ulangan 1 dan 2 selesai) ke
Dashboard.advance tanpa port serial. Ulangan ke-3 di lab dihentikan dengan STOP,
sehingga finish() tidak pernah dipanggil. Sebelum perbaikan, tabel tetap kosong.
"""

import csv
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from dashboard import QApplication, Dashboard  # noqa: E402

RUNS = [
    ROOT / "tests" / "data" / "20261211-145131-079257_BENCH.csv",
    ROOT / "tests" / "data" / "20261211-145149-608352_BENCH.csv",
]


def rows(path):
    with path.open(newline="") as f:
        reader = csv.reader(f)
        next(reader)
        return [tuple(int(v) for v in r[:13]) for r in reader]


def main():
    app = QApplication([])  # noqa: F841
    win = Dashboard()
    sent = []
    win.cmd = lambda *a: sent.append(a)
    win.record = lambda *a, **k: None
    win.end_record = lambda: None
    win.clock = SimpleNamespace(elapsed=0)
    with tempfile.TemporaryDirectory() as tmp:
        win.path = Path(tmp) / "x.csv"
        win.job = dict(
            kind="BENCH", mode=0, base=1000, step=2500, ub=50, us=150, hold=6,
            runs=[], phase=1, rows=[], origin=None, results=[], modes=[],
        )
        win.begin_trial = lambda: win.job.update(phase=1, rows=[], origin=None)
        t0 = None
        for path in RUNS:
            for row in rows(path):
                t0 = row[1] if t0 is None else t0
                win.clock.elapsed = row[1] - t0
                win.advance(row)
        assert len(win.job["runs"]) == 2, len(win.job["runs"])
        job = win.job
        # Operator menekan STOP pada ulangan ke-3 (sesuai log 145208).
        win.job = None
        n = win.table.rowCount()
        assert n == 2, f"tabel berisi {n} baris, diharapkan 2 (satu per ulangan selesai)"
        labels = [win.table.item(i, 0).text() for i in range(n)]
        assert labels == ["OL #1", "OL #2"], labels
        for i in range(n):
            for col in range(1, 7):
                item = win.table.item(i, col)
                assert item is not None and item.text(), (i, col)
        # Jalur finish() tetap menambah baris rerata ± SD.
        win.job = job
        win.finish()
        assert win.table.rowCount() == 3
        assert win.table.item(2, 0).text() == "OL rerata"
        assert "±" in win.table.item(2, 5).text(), win.table.item(2, 5).text()
    print("PASS tabel metrik terisi per ulangan Benchmark")


if __name__ == "__main__":
    main()
