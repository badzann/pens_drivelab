"""Rekaman runs/ dan urutan eksperimen BENCH / ID / 5 mode, tanpa Qt.

Logika dan urutan perintah sama dengan dashboard lama. Perbedaannya, perintah dikirim
lewat fungsi send() yang tidak memblok (antrean worker serial, FIFO). Hasil untuk GUI
dikumpulkan di self.out sebagai event dan dikuras GUI setelah tiap advance().
"""

import csv
import json
import os
import tempfile
import time
from datetime import datetime

import numpy as np

from analysis import metrics, predict, segments, tune
from protocol import COLUMNS

MODES = ["OL", "P", "PI", "PD", "PID"]
RPM_PER_PCT = 40  # fakta lab: 15% duty ≈ 600 RPM
NOT_FOR_OL = ("error_rpm", "error_pct", "IAE", "ISE", "TV_pct", "RMS_du")
PHASE_TIMEOUT_S = 2  # PHASE + SP/PWM masing-masing bisa menunggu 3 × 250 ms


def bench_cap(limit_pct):
    """Perkiraan RPM maksimum yang bisa dicapai pada batas duty."""
    return limit_pct * RPM_PER_PCT


class Recorder:
    """CSV 13 kolom F + session dan JSON metadata, format runs/ lama."""

    def __init__(self, folder, meta):
        self.folder = folder
        self.meta = meta  # fungsi -> dict metadata dasar
        self.file = None
        self.writer = None
        self.path = None
        self._pending_json = None
        self.events = []  # event MCU penting selama rekaman, mis. STOP lokal (D2.1)

    @property
    def active(self):
        return self.file is not None

    def open(self, kind, protocol=None):
        if self._pending_json is not None:
            raise RuntimeError("Rekaman sebelumnya belum selesai.")
        self.folder.mkdir(exist_ok=True, parents=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = self.folder / f"{stamp}_{kind}.csv"
        if path.exists() or path.with_suffix(".metrics.json").exists():
            raise FileExistsError(f"Rekaman sudah ada: {path.name}")
        meta = dict(self.meta(), started_at=stamp, test_type=kind, protocol=protocol or {})
        metadata = path.with_suffix(".json")
        with metadata.open("x", encoding="utf-8") as out:
            json.dump(meta, out, indent=2)
        self.path = path
        self._pending_json = metadata
        self.events = []
        try:
            self.file = path.open("x", newline="")
            self.writer = csv.writer(self.file)
            self.writer.writerow(COLUMNS + ["session"])
        except Exception as exc:
            self.close("abort", str(exc))
            raise

    def write(self, row, session):
        if self.file:
            self.writer.writerow([*row, session])

    def note(self, t_s, payload):
        if self._pending_json is not None:
            self.events.append(dict(t_s=round(t_s, 3), payload=payload))

    def close_csv(self):
        # close() bisa gagal saat flush. Jangan pakai ulang writer yang sudah gagal.
        file, self.file, self.writer = self.file, None, None
        if file is not None:
            file.close()

    def close(self, reason="manual_stop", message=""):
        # Hanya finalisasi JSON yang dibuat oleh open() ini, sekali per rekaman.
        path, self._pending_json = self._pending_json, None
        self.close_csv()
        if path is None:
            return ""
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
            meta["end"] = dict(reason=reason, message=message,
                               ended_at=datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
            if self.events:
                meta["events"] = self.events
            # Ganti JSON hanya setelah seluruh isi berhasil ditulis dan ditutup.
            tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                              suffix=".tmp", delete=False)
            try:
                with tmp:
                    json.dump(meta, tmp, indent=2)
                os.replace(tmp.name, path)
            finally:
                if os.path.exists(tmp.name):
                    os.unlink(tmp.name)
        except (OSError, ValueError) as exc:
            return f"Gagal memperbarui JSON {path.name}: {exc}"
        return ""


class Experiment:
    def __init__(self, kind, send, recorder, *, mode, base, step, ub, us, hold, pid,
                 factor, tf, aw, limit, modes=(), bases=(), amp=0, quantize=lambda: False):
        self.kind = kind
        self.send = send
        self.recorder = recorder
        self.quantize = quantize
        self.mode, self.base, self.step = mode, base, step
        self.ub, self.us, self.hold = ub, us, hold
        self.pid, self.factor, self.tf, self.aw, self.limit = pid, factor, tf, aw, limit
        self.modes, self.bases, self.amp = list(modes), list(bases), amp
        self.runs, self.results, self.models = [], [], []
        self.phase, self.rows, self.origin = 0, [], None
        self.acked = False  # phase 0 juga dipakai selama setup, MODE dan END
        self.out = []

    def protocol(self):
        keys = ("kind", "mode", "base", "step", "ub", "us", "hold", "phase", "origin",
                "pid", "factor", "tf", "aw", "limit", "modes", "bases", "amp")
        return {k: getattr(self, k) for k in keys}

    def emit(self, *event):
        self.out.append(event)

    def begin_trial(self):
        self.acked = False
        cmds = [("SP", self.base)]
        if not self.mode:
            cmds.append(("PWM", self.ub))
        self.send(cmds, self._begin)

    def _begin(self):
        self.recorder.open(self.kind, self.protocol())
        self.rows = []
        self._expect_phase(1)
        self.send([("TEST", "BEGIN", self.kind)], self._phase_acked)
        self.emit("note", f"{self.kind} {MODES[self.mode]} · ulangan {len(self.runs) + 1}/3")

    def _expect_phase(self, phase, elapsed=None):
        self.phase, self.origin = phase, None
        self.wait_since = elapsed
        self.deadline = time.monotonic() + PHASE_TIMEOUT_S

    def _phase_acked(self):
        self.acked = True

    def advance(self, row, elapsed):
        if row[2] == 4:
            raise ValueError("FAULT saat eksperimen.")
        if self.phase == 0:
            if self.acked and row[2] == 0 and abs(row[6]) < 300:
                if len(self.runs) == 3:
                    self.finish()
                else:
                    self.begin_trial()
            return
        phase = (row[12] >> 6) & 3
        # IDLE masih wajar sebelum fase pertama, tetapi bukan setelah uji berjalan.
        if phase == 0 and (self.phase != 1 or self.origin is not None):
            raise ValueError("Eksperimen dihentikan di firmware.")
        if self.origin is None:
            if self.wait_since is None:
                self.wait_since = elapsed
            if (elapsed - self.wait_since >= PHASE_TIMEOUT_S * 1_000_000
                    or time.monotonic() >= self.deadline):
                missing = "penanda perubahan" if phase == self.phase and phase > 1 else "telemetri"
                raise ValueError(f"Batas waktu fase {self.phase}: {missing} tidak diterima.")
        elif phase != self.phase:
            raise ValueError(f"Eksperimen terputus di fase {self.phase} (diterima fase {phase}).")
        if not phase:
            return
        if self.rows:
            # Sama dengan analysis.columns, tetapi deteksi saat motor masih berjalan.
            prev = self.rows[-1]
            dt = (row[1] - prev[1]) % 2**32
            if (row[0] - prev[0]) % 65536 != 1 or not 10000 <= dt <= 35000:
                raise ValueError(f"Telemetri terputus di fase {self.phase} (seq {prev[0]} → {row[0]}).")
        self.rows.append(row)
        if phase != self.phase:
            return
        if self.origin is None:
            if phase != 1 and not row[12] & 256:
                return
            self.origin = elapsed
        duration = self.hold if self.kind == "ID" else (6 if phase == 1 else 12)
        # F berisi marker bisa tiba sebelum callback ACK. Simpan marker, tahan transisi.
        if not self.acked or elapsed - self.origin < duration * 1e6:
            return
        self.acked = False
        if phase == 1 or (phase == 2 and self.kind == "ID"):
            following = phase + 1
            if self.mode:
                value = ("SP", self.step if following == 2 else self.base)
            else:
                value = ("PWM", self.us if following == 2 else self.ub)
            self._expect_phase(following, elapsed)
            self.send([("TEST", "PHASE", following), value], self._phase_acked)
        else:
            self.phase, self.origin = 0, None
            self.send([("TEST", "END")], self._end_acked)
            # Hentikan CSV di batas sampel lama. Alasan akhir menunggu ACK / kegagalan.
            self.recorder.close_csv()

    def _end_acked(self):
        error = self.recorder.close("completed")
        if error:
            self.emit("record_error", error)
        self.runs.append(self.rows)
        if self.kind == "BENCH":
            self.bench_repetition()
        self.acked = True

    def bench_repetition(self):
        m = metrics(self.rows, self.step, self.base)
        self.results.append(m)
        t, a, _ = segments(self.rows, 2)
        name = f"{MODES[self.mode]} #{len(self.runs)}"
        self.emit("repetition", name, self.mode, self.step, [m], t, a[:, 7] / 10)
        record = {k: float(v) if np.isfinite(v) else None for k, v in m.items()}
        record["mode"] = MODES[self.mode]
        self.recorder.path.with_suffix(".metrics.json").write_text(json.dumps(record, indent=2))

    def finish(self):
        if self.kind == "ID":
            self.finish_id()
        else:
            self.finish_bench()

    def finish_id(self):
        model, g, r2 = tune(self.runs, self.pid, self.factor)
        meanrpm = np.mean([np.mean(segments(run, 2)[2][:, 7]) / 10 for run in self.runs])
        self.models.append((meanrpm, model, g, r2, meanrpm / 40 - model[0] * self.ub / 10))
        self.emit("text", f"ID @ {meanrpm:.0f} RPM · K={model[0]:.3g}, τ={model[1]:.3g}, "
                          f"θ={model[2]:.3g}, R²={r2:.3f}")
        if self.bases:
            self.ub = round(10 * self.bases.pop(0))
            self.us = self.ub + self.amp
            self.runs = []
            self.begin_trial()
            return
        _, model, g, r2, offset = min(self.models, key=lambda item: abs(item[0] - 2000))
        t, y = predict(model, g, self.base, self.step, self.limit, tf=self.tf, aw=self.aw,
                       offset=offset, quantize=self.quantize())
        self.emit("prediction", t, y)
        outside = np.flatnonzero(abs(y - self.step) > 0.02 * (self.step - self.base))
        settling = (
            f"{t[outside[-1] + 1]:.2f} s"
            if len(outside) and outside[-1] + 1 < len(t)
            else ("0 s" if not len(outside) else ">12 s")
        )
        os_pct = 100 * max(0, y.max() - self.step) / (self.step - self.base)
        self.emit("proposal", g, 4 if self.pid else 2)
        self.emit("text", f"K, τ, θ = {np.round(model, 4)} · R² min {r2:.4f}\n"
                          f"Kp, Ki, Kd = {np.round(g, 4)}\n"
                          f"Prediksi OS {os_pct:.1f}%, settling {settling}")
        self.emit("done", "Step ID selesai. Periksa usulan sebelum Terapkan usulan.")

    def finish_bench(self):
        name = MODES[self.mode]
        lines = [f"{name} · rerata ± SD (3 ulangan)"]
        for key in self.results[0]:
            if not self.mode and key in NOT_FOR_OL:
                continue
            vals = np.asarray([m[key] for m in self.results], dtype=float)
            vals = vals[np.isfinite(vals)]
            lines.append(f"{key}  {vals.mean():.3g} ± {vals.std(ddof=1):.2g}"
                         if len(vals) > 1 else f"{key}  N/A")
        self.emit("text", "\n".join(lines))
        self.emit("summary", f"{name} rerata", self.mode, self.step, list(self.results))
        if self.modes:
            self.mode = self.modes.pop(0)
            self.runs, self.results = [], []
            self.acked = False
            self.send([("MODE", self.mode)], self.begin_trial)
            return
        self.emit("done", "Eksperimen selesai. Rekaman tersimpan di folder runs.")
