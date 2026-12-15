"""Regresi tabel metrik Benchmark: ulangan yang selesai harus langsung tampil di tabel.

Memutar ulang dua CSV BENCH nyata (11-12-2026, ulangan 1 dan 2 selesai) melalui
Dashboard.on_frame tanpa port serial. Di lab, ulangan ke-3 dihentikan dengan STOP,
jadi finish() tidak pernah dipanggil; tabel tetap harus berisi dua ulangan.
Data ini mode OL: kolom error/IAE/TV harus "—" (keputusan 4A).
"""

import csv
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from dashboard import TABLE, Dashboard, QApplication  # noqa: E402
from experiment import Experiment  # noqa: E402

RUNS = [
    ROOT / "tests" / "data" / "20261211-145131-079257_BENCH.csv",
    ROOT / "tests" / "data" / "20261211-145149-608352_BENCH.csv",
]


def rows(path):
    with path.open(newline="") as f:
        reader = csv.reader(f)
        next(reader)
        return [tuple(int(v) for v in r[:13]) for r in reader]


def column(key):
    return next(i for i, (_, k, _) in enumerate(TABLE) if k == key)


def main():
    app = QApplication.instance() or QApplication([])  # noqa: F841
    win = Dashboard()
    sent = []
    win.worker.submit = lambda tag, cmds: sent.extend(c[0] for c in cmds)
    with tempfile.TemporaryDirectory() as tmp:
        win.output = Path(tmp)
        exp = Experiment("BENCH", win.send_experiment, win.recorder, mode=0, base=1000,
                         step=2500, ub=50, us=150, hold=6, pid=0, factor=2, tf=0.06, aw=True,
                         limit=15.0)
        win.exp = exp
        exp.begin_trial()
        win.drain(exp)
        for path in RUNS:
            for row in rows(path):
                win.on_frame(row)
        assert len(exp.runs) == 2, len(exp.runs)
        assert sent[:3] == ["SP", "PWM", "TEST"], sent[:3]
        saved = sorted(Path(tmp).glob("*.metrics.json"))
        assert len(saved) == 2
        assert '"mode": "OL"' in saved[0].read_text()
        # Operator menekan STOP pada ulangan ke-3 (sesuai log 145208).
        win.exp = None
        n = win.table.rowCount()
        assert n == 2, f"tabel berisi {n} baris, diharapkan 2 (satu per ulangan selesai)"
        labels = [win.table.item(i, 0).text() for i in range(n)]
        assert labels == ["OL #1", "OL #2"], labels
        for i in range(n):
            for col in range(1, len(TABLE)):
                item = win.table.item(i, col)
                assert item is not None and item.text(), (i, col)
            assert win.table.item(i, column("IAE")).text() == "—"
            assert win.table.item(i, column("error_rpm")).text() == "—"
            assert win.table.item(i, column("rpm_final")).text() not in ("—", "N/A")
        # Jalur finish() tetap menambah baris rerata ± SD.
        exp.finish()
        win.drain(exp)
        assert win.table.rowCount() == 3
        assert win.table.item(2, 0).text() == "OL rerata"
        assert "±" in win.table.item(2, column("rpm_final")).text()
        assert "IAE" not in win.result.toPlainText(), "metrik error tidak ditampilkan untuk OL"
        win.close()
    print("PASS tabel metrik terisi per ulangan Benchmark")


if __name__ == "__main__":
    main()
