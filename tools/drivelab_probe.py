#!/usr/bin/env python3
"""PENS DriveLab D1 - alat probe: logger CSV, kurva statis, dan shell perintah.

Bicara protokol serial v1 (spesifikasi bagian 6) dengan firmware D1.
Kebutuhan: Python 3.8+ dan pyserial (pip install pyserial).

Contoh:
  python drivelab_probe.py log    --port COM5 --seconds 60 --out log60.csv
  python drivelab_probe.py static --port COM5 --dir 0 --out static_cw.csv
  python drivelab_probe.py shell  --port COM5
"""

from timeline import Timeline
import argparse
import csv
import json
import queue
import subprocess
import sys
import threading
import time

PROTO = 1
F_FIELDS = [
    "seq",
    "t_us",
    "st",
    "md",
    "dr",
    "sp",
    "rpm10",
    "pv10",
    "dcnt",
    "u10",
    "v_mV",
    "i_mA",
    "fl",
]
STATES = {0: "IDLE", 1: "RUNNING", 2: "REVERSING", 3: "TUNING", 4: "FAULT"}
ACK_NAMES = {
    0: "OK",
    2: "UNKNOWN_VERB",
    3: "BAD_ARG",
    4: "OUT_OF_RANGE",
    5: "WRONG_STATE",
    6: "LOCKED",
    7: "FAULT_ACTIVE",
    8: "NO_SESSION",
}


# ---------------------------------------------------------------- bingkai
def xor_sum(payload: bytes) -> int:
    c = 0
    for b in payload:
        c ^= b
    return c


def wrap(payload: str) -> bytes:
    raw = payload.encode("ascii")
    return b"$" + raw + b"*%02X\n" % xor_sum(raw)


def unwrap(line: bytes):
    """line: satu baris tanpa LF. Mengembalikan payload (str) atau None bila tidak valid."""
    line = line.rstrip(b"\r")
    i = line.rfind(b"$")
    if i < 0:
        return None
    body = line[i + 1 :]
    if len(body) < 4 or body[-3:-2] != b"*":
        return None
    try:
        want = int(body[-2:], 16)
    except ValueError:
        return None
    payload = body[:-3]
    if xor_sum(payload) != want:
        return None
    try:
        return payload.decode("ascii")
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------- port
class ExecPort:
    """Port tiruan: menjalankan program (simulator firmware) dan memakai stdin/stdout-nya."""

    def __init__(self, cmd):
        self.p = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0
        )

    def read(self, n):
        return (
            self.p.stdout.read1(n)
            if hasattr(self.p.stdout, "read1")
            else self.p.stdout.read(n)
        )

    def write(self, b):
        self.p.stdin.write(b)
        self.p.stdin.flush()

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        self.p.terminate()


def open_port(name: str):
    if name.startswith("exec:"):
        return ExecPort(name[5:].split())
    import serial  # pyserial

    # Membuka port membuat Due reset [V]. Tunggu frame I di Link.connect().
    return serial.Serial(name, 115200, timeout=0.05, write_timeout=1.0)


# ---------------------------------------------------------------- link
class Sample(list):
    pass


class CommandCancelled(Exception):
    """Perintah normal dibatalkan oleh pemilik Link atau perubahan sesi."""


class Link:
    def __init__(self, port):
        self.port = port
        self.epoch = 0
        self.alive = True
        self.fq = queue.Queue()  # frame F: list[int]
        self.events = []  # (waktu, payload) untuk E dan I
        self.local_stop_index = 0  # posisi E,STOP,L terakhir yang belum ditangani GUI (mulai 1)
        self.status = {}  # frame S terakhir
        self.ident = None  # frame I terakhir
        self.wave = None  # frame W terakhir (D2.1): (n, period_us, high_us, level, pwm)
        self.wave_at = 0.0  # time.monotonic() saat W terakhir diterima
        self.acks = {}  # id -> (kode, detail)
        self.ack_cv = threading.Condition()
        self.next_id = 1
        self.hb = False
        self.bad_frames = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._heartbeat, daemon=True).start()

    # --- penerimaan
    def _reader(self):
        buf = b""
        while self.alive:
            try:
                chunk = self.port.read(256)
            except Exception:
                break
            if not chunk:
                if hasattr(self.port, "p") and self.port.p.poll() is not None:
                    break
                continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._dispatch(line)
            if len(buf) > 512:
                buf = b""
        self.alive = False

    def _dispatch(self, line):
        p = unwrap(line)
        if p is None:
            if line.strip():
                self.bad_frames += 1
            return
        f = p.split(",")
        t = f[0]
        try:
            if t == "F" and len(f) == 14:
                row = Sample(int(x) for x in f[1:])
                row.epoch = self.epoch
                row.received_at = time.monotonic()
                self.fq.put(row)
            elif t == "W" and len(f) == 6:
                self.wave = tuple(int(x) for x in f[1:])
                self.wave_at = time.monotonic()
            elif t == "A":
                with self.ack_cv:
                    self.acks[int(f[1])] = (int(f[3]), f[4] if len(f) > 4 else "")
                    self.ack_cv.notify_all()
            elif t == "S":
                keys = [
                    "seq",
                    "uptime_ms",
                    "st",
                    "fault",
                    "md",
                    "dr",
                    "auth",
                    "kp",
                    "ki",
                    "kd",
                    "tf_ms",
                    "spr",
                    "aw",
                    "sp_max",
                    "rpm_ref",
                    "cpr",
                    "tmax_us",
                    "ovr",
                    "drop",
                    "rxerr",
                    "boot_id",
                ]
                self.status = dict(zip(keys, f[1:]))
            elif t == "I":
                self.ident = f[1:]
                self.events.append((time.time(), p))
            elif t == "E":
                with self.ack_cv:
                    if len(f) > 2 and f[2] == "BOOT":
                        self.epoch += 1
                        self.ack_cv.notify_all()
                    if f[2:4] == ["STOP", "L"] and self.hb:
                        self.local_stop_index = len(self.events) + 1
                        self.ack_cv.notify_all()
                    self.events.append((time.time(), p))
            else:
                self.bad_frames += 1
        except (ValueError, IndexError):
            self.bad_frames += 1

    # --- pengiriman
    def _heartbeat(self):
        n = 0
        while self.alive:
            if self.hb:
                n += 1
                try:
                    with self.lock:
                        self.port.write(wrap("H,%d" % n))
                except Exception:
                    break
            time.sleep(0.2)  # 5 Hz

    def command(self, verb, *args, retries=3, timeout=0.25, cancel=None, epoch=None):
        """Kirim perintah, tunggu ack. Mengembalikan (kode, detail). Perintah bersifat idempoten."""
        def cancelled():
            # Hentikan batch worker sejak E diterima, termasuk retry sebelum poll Qt.
            # STOP prioritas, BYE dan handshake tidak memakai cancel.
            return ((cancel is not None and (cancel.is_set() or self.local_stop_index))
                    or (epoch is not None and epoch != self.epoch))

        cid = self.next_id
        self.next_id += 1
        payload = "C,%d,%s" % (cid, ",".join([verb] + [str(a) for a in args]))
        for _ in range(retries):
            with self.lock:
                # STOP bisa datang saat menunggu lock milik heartbeat.
                if cancelled():
                    raise CommandCancelled
                self.port.write(wrap(payload))
            with self.ack_cv:
                self.ack_cv.wait_for(lambda: cancelled() or cid in self.acks, timeout)
                # ACK yang sudah diterima tetap sah saat STOP, tetapi tidak lintas BOOT.
                if cid in self.acks and (epoch is None or epoch == self.epoch):
                    return self.acks.pop(cid)
                if cancelled():
                    self.acks.pop(cid, None)
                    raise CommandCancelled
        raise TimeoutError("tidak ada ack untuk %s" % payload)

    def connect(self, boot_wait=3.0, cal=None):
        """Tunggu frame I (boot), kirim HELLO, lalu semua CAL (bagian 6, aturan Boot)."""
        t0 = time.time()
        while self.ident is None and time.time() - t0 < boot_wait:
            time.sleep(0.05)
        code, det = self.command("HELLO", PROTO)
        if code != 0:
            raise RuntimeError(
                "HELLO ditolak: %s %s" % (ACK_NAMES.get(code, code), det)
            )
        self.hb = True
        for k, v in (cal or {}).items():
            code, det = self.command("CAL", k, v)
            if code != 0:
                raise RuntimeError(
                    "CAL %s ditolak: %s %s" % (k, ACK_NAMES.get(code, code), det)
                )

    def safe_stop(self):
        """Dipanggil di blok finally: berusaha menghentikan motor, tidak pernah melempar."""
        try:
            self.command("STOP", retries=5, timeout=0.2)
        except Exception as e:
            print(
                "PERINGATAN: STOP tidak di-ack (%s). Matikan catu 24 V." % e,
                file=sys.stderr,
            )

    def close(self):
        self.hb = False
        self.alive = False
        try:
            self.port.close()
        except Exception:
            pass


# ---------------------------------------------------------------- perekam
class Recorder:
    """Menulis frame F ke CSV apa adanya dan menghitung kehilangan frame dari seq."""

    def __init__(self, path):
        self.f = open(path, "w", newline="")
        self.w = csv.writer(self.f)
        self.w.writerow(F_FIELDS + ["session"])
        self.rows = []
        self.lost = 0
        self.clock = Timeline()

    def add(self, row):
        self.clock.add(row[0], row[1], getattr(row, "epoch", None))
        self.lost = self.clock.lost
        self.w.writerow([*row, self.clock.session])
        self.rows.append(row)

    def close(self):
        self.f.close()


def drain(link, rec):
    n = 0
    while True:
        try:
            rec.add(link.fq.get_nowait())
            n += 1
        except queue.Empty:
            return n


def hold(link, rec, seconds):
    end = time.time() + seconds
    while time.time() < end:
        drain(link, rec)
        if not link.alive:
            raise RuntimeError("koneksi putus")
        st = link.status.get("st")
        if st is not None and int(st) == 4:
            raise RuntimeError("firmware FAULT (kode %s)" % link.status.get("fault"))
        time.sleep(0.01)
    drain(link, rec)


# ---------------------------------------------------------------- perintah
def load_cal(path):
    if not path:
        return {}
    with open(path) as fh:
        d = json.load(fh)
    return {
        k: d[k]
        for k in ("CPR", "ESIGN", "VK", "IOFF", "ISENS", "OVS", "UMAX", "ILIM")
        if k in d
    }


def cmd_log(a):
    link = Link(open_port(a.port))
    rec = Recorder(a.out)
    try:
        link.connect(cal=load_cal(a.cal))
        t0 = time.time()
        while time.time() - t0 < a.seconds:
            if not link.alive:
                raise RuntimeError("koneksi putus")
            drain(link, rec)
            time.sleep(0.01)
        drain(link, rec)
    finally:
        link.safe_stop()
        link.close()
        rec.close()
    n = len(rec.rows)
    exp = a.seconds * 50
    print("frame F diterima : %d (harapan sekitar %d)" % (n, exp))
    print("frame hilang (seq): %d" % rec.lost)
    print("frame rusak       : %d" % link.bad_frames)
    s = link.status
    if s:
        print(
            "firmware          : tmax_us=%s ovr=%s drop=%s rxerr=%s"
            % (s.get("tmax_us"), s.get("ovr"), s.get("drop"), s.get("rxerr"))
        )
    return 0 if rec.lost == 0 else 1


def cmd_static(a):
    link = Link(open_port(a.port))
    rec = Recorder(a.out)
    steps = list(range(a.step, a.max + 1, a.step))
    if a.max >= 90 and not a.ovs:
        print(
            "CATATAN: duty %d%% bisa melewati batas OVERSPEED bawaan 4025 RPM (fault, motor berhenti). "
            "Setelah G4, beri --ovs sesuai data." % a.max
        )
    plan = steps + steps[-2::-1] + [0]  # naik lalu turun
    summary = []
    failed = False
    try:
        cal = load_cal(a.cal)
        if a.ovs:
            cal["OVS"] = a.ovs
        link.connect(cal=cal)
        for c, d in (("DIR", a.dir),):
            code, det = link.command(c, d)
            if code != 0:
                raise RuntimeError(
                    "%s ditolak: %s %s" % (c, ACK_NAMES.get(code, code), det)
                )
        if link.ident and link.ident[2].startswith("D2"):
            code, detail = link.command("MODE", 0)
            if code:
                raise RuntimeError("MODE OL: " + detail)
        code, detail = link.command("PWM", 0)
        if code:
            raise RuntimeError("PWM 0: " + detail)
        code, det = link.command("START")
        if code != 0:
            raise RuntimeError(
                "START ditolak: %s %s" % (ACK_NAMES.get(code, code), det)
            )
        for pct in plan:
            code, det = link.command("PWM", pct * 10)
            if code != 0:
                raise RuntimeError(
                    "PWM ditolak: %s %s" % (ACK_NAMES.get(code, code), det)
                )
            mark = len(rec.rows)
            hold(link, rec, a.hold)
            if len(rec.rows) <= mark:
                raise RuntimeError("tidak ada frame F selama langkah %d%%" % pct)
            t_start = rec.rows[mark][1]
            win = [
                r
                for r in rec.rows[mark:]
                if (r[1] - t_start) & 0xFFFFFFFF >= (a.hold - a.avg) * 1e6
            ]
            if win:
                n = len(win)
                summary.append(
                    [
                        pct,
                        n,
                        sum(r[7] for r in win) / n / 10.0,
                        sum(r[10] for r in win) / n,
                        sum(r[11] for r in win) / n,
                        "up" if len(summary) < len(steps) else "down",
                    ]
                )
                print(
                    "PWM %3d%%  rpm %8.1f  V %7.0f mV  I %6.0f mA"
                    % (pct, summary[-1][2], summary[-1][3], summary[-1][4])
                )
    except KeyboardInterrupt:
        print("Dihentikan pengguna.")
    except (RuntimeError, TimeoutError) as e:
        print("BERHENTI: %s" % e, file=sys.stderr)
        failed = True
    finally:
        link.safe_stop()
        link.close()
        rec.close()
    sp = a.out.rsplit(".", 1)[0] + "_summary.csv"
    with open(sp, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            ["pwm_pct", "n_samples", "rpm_mean", "v_mV_mean", "i_mA_mean", "direction"]
        )
        w.writerows(summary)
    print(
        "frame hilang: %d, frame rusak: %d. Ringkasan: %s"
        % (rec.lost, link.bad_frames, sp)
    )
    return 2 if failed else 0


def cmd_shell(a):
    link = Link(open_port(a.port))
    print(
        "Perintah: hello | bye | get | start | stop | pwm <0..1000> | dir <0|1> | clear | cal <KUNCI> <nilai> | raw VERB,arg..."
    )
    print("PWM dalam persen x 10 (500 = 50,0%). Ketik q untuk keluar (motor di-STOP).")
    try:
        link.connect(cal=load_cal(a.cal))
        print("terhubung. Firmware:", link.ident)
        while True:
            try:
                line = input("> ").strip()
            except EOFError:
                break
            if not line:
                continue
            if line == "q":
                break
            parts = line.replace(",", " ").split()
            verb = parts[0].upper()
            if verb == "GET":
                parts = ["GET", parts[1].upper() if len(parts) > 1 else "STATUS"]
            if verb == "RAW" and len(parts) == 1:
                print("raw VERB,arg...")
                continue
            if verb == "RAW":
                parts = parts[1:]
                verb = parts[0].upper()
            try:
                code, det = link.command(verb, *parts[1:])
            except TimeoutError as e:
                print("TIDAK ADA ACK:", e)
                continue
            print("ack:", ACK_NAMES.get(code, code), det)
            time.sleep(0.1)
            try:
                f = link.fq.get_nowait()
                while not link.fq.empty():
                    f = link.fq.get_nowait()
                print(
                    "F terakhir: " + " ".join("%s=%s" % kv for kv in zip(F_FIELDS, f)),
                    "(%s)" % STATES.get(f[2]),
                )
            except queue.Empty:
                pass
    finally:
        link.safe_stop()
        link.close()
    return 0


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("log", "static", "shell"):
        p = sub.add_parser(name)
        p.add_argument(
            "--port",
            required=True,
            help="COM5, atau exec:<program> untuk uji dengan simulator",
        )
        p.add_argument(
            "--cal", help="berkas JSON kalibrasi: CPR, ESIGN, VK, IOFF, ISENS, OVS"
        )
        if name == "log":
            p.add_argument("--seconds", type=float, default=60)
            p.add_argument("--out", default="log.csv")
        if name == "static":
            p.add_argument(
                "--dir", type=int, choices=(0, 1), default=0, help="0 CW, 1 CCW"
            )
            p.add_argument("--step", type=int, default=5, help="langkah duty, persen")
            p.add_argument("--max", type=int, default=15, help="duty maksimum, persen")
            p.add_argument(
                "--hold", type=float, default=4.0, help="lama tahan tiap langkah, detik"
            )
            p.add_argument(
                "--avg",
                type=float,
                default=1.5,
                help="jendela rata-rata di akhir tahan, detik",
            )
            p.add_argument(
                "--ovs",
                type=int,
                help="batas OVERSPEED RPM (CAL OVS); bawaan firmware 4025",
            )
            p.add_argument("--out", default="static.csv")
    a = ap.parse_args()
    sys.exit({"log": cmd_log, "static": cmd_static, "shell": cmd_shell}[a.cmd](a))


if __name__ == "__main__":
    main()
