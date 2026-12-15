#!/usr/bin/env python3
"""Ringkasan CSV frame F dari drivelab_probe.py (untuk G1-G3).

  python tools\\log_stats.py log_putar10.csv --turns 10
  python tools\\log_stats.py log_diam.csv

Menampilkan rata-rata, simpangan baku, min dan maks untuk v_mV, i_mA, rpm10,
jumlah dcnt, dan (dengan --turns) perkiraan CPR dan tanda encoder.
Perkiraan IOFF hanya benar bila arus sebenarnya 0 A (catu 24 V mati) dan log
direkam dengan IOFF dan ISENS yang sama seperti nilai --ioff dan --isens di bawah.
"""

from timeline import Timeline
import argparse
import csv
import statistics as st


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("csv")
    ap.add_argument(
        "--turns", type=float, help="jumlah putaran poros selama log, untuk CPR"
    )
    ap.add_argument(
        "--ioff",
        type=float,
        default=1640.32,
        help="IOFF (mV) yang dipakai firmware saat log",
    )
    ap.add_argument(
        "--isens",
        type=float,
        default=122.1,
        help="ISENS (mV/A) yang dipakai firmware saat log",
    )
    a = ap.parse_args()

    with open(a.csv, newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        raise SystemExit("CSV kosong")
    clock = Timeline()
    start = 0
    for idx, row in enumerate(rows):
        if clock.add(int(row["seq"]), int(row["t_us"]), row.get("session")):
            start = idx
    if start:
        print(
            "Reset terdeteksi. Statistik hanya untuk sesi terakhir. Pastikan seluruh putaran berada di sesi ini."
        )
        a.turns = None
    rows = rows[start:]
    n = len(rows)
    dur = clock.elapsed / 1e6
    print(
        "frame: %d, durasi: %.1f s, state: %s"
        % (n, dur, sorted({r["st"] for r in rows}))
    )

    for col, unit in (("v_mV", "mV"), ("i_mA", "mA"), ("rpm10", "RPM x10")):
        v = [int(r[col]) for r in rows]
        print(
            "%-6s rata-rata %9.1f  simpangan %7.1f  min %7d  maks %7d  (%s)"
            % (col, st.mean(v), st.pstdev(v), min(v), max(v), unit)
        )

    d = [int(r["dcnt"]) for r in rows]
    total = sum(d)
    print(
        "dcnt   jumlah %d, tick dengan gerak: %d dari %d"
        % (total, sum(1 for x in d if x), n)
    )
    if a.turns:
        print(
            "CPR    |jumlah| / putaran = %.1f   tanda: %s"
            % (
                abs(total) / a.turns,
                "positif (CW menaikkan count, ESIGN=1)"
                if total > 0
                else "negatif (pakai CAL ESIGN -1 bila putaran tadi CW)"
                if total < 0
                else "nol (tidak ada gerak)",
            )
        )
        print(
            "       Putar searah jarum jam melihat dari poros, dan pastikan jumlah putaran tepat."
        )

    i_mean = st.mean(int(r["i_mA"]) for r in rows)
    raw = a.ioff + i_mean / 1000.0 * a.isens
    print(
        "IOFF   bila arus sebenarnya 0 A: %.1f mV (log memakai IOFF %.2f dan ISENS %.1f)"
        % (raw, a.ioff, a.isens)
    )


if __name__ == "__main__":
    main()
