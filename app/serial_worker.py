"""Satu thread untuk semua I/O perintah serial. Thread GUI tidak pernah menunggu ack.

GUI memanggil open/submit/stop/close (tidak memblok). Hasil kembali lewat signal:
linkUp(info), linkDown(alasan), done(tag, ok, pesan, kegagalan). Telemetri F dibaca thread
pembaca milik Link dan dikuras GUI dari link.fq tanpa menunggu.

stop() dan close() mendahului antrean: perintah normal yang belum terkirim dibatalkan,
dan batch yang sedang berjalan berhenti sebelum perintah berikutnya.
"""

import sys
import threading
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, Signal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from drivelab_probe import Link, ACK_NAMES, CommandCancelled  # noqa: E402

FIRMWARE = ["PDL", "1"]
VERSIONS = ("D2.0", "D2.1")  # D2.1: CAL UMAX juga diterima saat RUNNING
STOP_LOST = "STOP tidak di-ack. Matikan catu 24 V dan periksa kabel USB."


class SerialWorker(QObject):
    linkUp = Signal(object)
    linkDown = Signal(str)
    done = Signal(str, bool, str, object)  # kegagalan: (jenis, perintah) atau None

    def __init__(self):
        super().__init__()
        self.link = None
        self._cv = threading.Condition()
        self._normal = deque()
        self._urgent = deque()
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._run, name="serial-worker", daemon=True)
        self._thread.start()

    # ------------------------------------------------ API untuk thread GUI
    def open(self, opener, calibration):
        self._put(False, ("open", opener, calibration))

    def submit(self, tag, commands):
        self._put(False, ("cmds", tag, [tuple(c) for c in commands]))

    def stop(self, tag="stop", verb="STOP"):
        self._put(True, ("stop", tag, verb), "Dibatalkan oleh STOP.")

    def close(self, reason=""):
        self._put(True, ("close", reason), "Dibatalkan: koneksi ditutup.")

    def shutdown(self, timeout=3.0):
        self._put(True, ("quit",), "Dibatalkan: aplikasi ditutup.")
        self._thread.join(timeout)

    def _put(self, urgent, item, cancel_message=""):
        dropped = []
        with self._cv:
            if urgent:
                self._cancel.set()
                link = self.link
                if link:
                    # Jangan tunggu lock tulis serial di thread GUI.
                    with link.ack_cv:
                        link.ack_cv.notify_all()
                dropped = [old[1] for old in self._normal if old[0] == "cmds"]
                self._normal.clear()
                self._urgent.append(item)
            else:
                self._normal.append(item)
            self._cv.notify()
        for tag in dropped:
            self.done.emit(tag, False, cancel_message, ("cancelled", None))

    # ------------------------------------------------ thread worker
    def _run(self):
        while True:
            with self._cv:
                while not self._urgent and not self._normal:
                    self._cv.wait()
                if self._urgent:
                    item = self._urgent.popleft()
                    self._cancel.clear()
                else:
                    item = self._normal.popleft()
            kind = item[0]
            if kind == "quit":
                self._close("")
                return
            getattr(self, "_" + kind)(*item[1:])

    def _open(self, opener, calibration):
        if self.link:
            self._close("")
        try:
            link = Link(opener())
        except Exception as exc:
            self.linkDown.emit(f"Gagal membuka port: {exc}")
            return
        try:
            link.connect(cal=calibration)
            code, detail = link.command("GET", "STATUS")
            if code:
                raise RuntimeError(f"GET STATUS ditolak: {ACK_NAMES.get(code, code)} {detail}")
            deadline = time.monotonic() + 1
            while (not link.status or not link.ident) and time.monotonic() < deadline:
                time.sleep(0.01)
            if not link.ident or link.ident[:2] != FIRMWARE or link.ident[2:3] not in [[v] for v in VERSIONS]:
                raise RuntimeError("Upload firmware DriveLab D2.1.")
            if not link.status:
                raise RuntimeError("Status firmware belum diterima.")
        except Exception as exc:
            try:
                if link.alive:
                    link.command("BYE", retries=1)
            except Exception:
                pass
            link.close()
            self.linkDown.emit(str(exc) or type(exc).__name__)
            return
        self._epoch = link.epoch
        self.link = link
        self.linkUp.emit(
            {"ident": list(link.ident), "status": dict(link.status), "calibration": calibration}
        )

    def _cmds(self, tag, commands):
        link = self.link
        if not link or not link.alive:
            self.done.emit(tag, False, "Hubungkan Arduino Due.", ("offline", None))
            return
        for command in commands:
            if self._cancel.is_set():
                self.done.emit(tag, False, "Dibatalkan oleh STOP.", ("cancelled", command[0]))
                return
            verb = command[0]
            try:
                code, detail = link.command(*command, cancel=self._cancel, epoch=self._epoch)
            except CommandCancelled:
                if link.epoch != self._epoch:
                    self._close("MCU memulai sesi baru (reset). Hubungkan kembali.", bye=False)
                self.done.emit(tag, False, "Perintah dibatalkan.", ("cancelled", verb))
                return
            except TimeoutError:
                self.done.emit(tag, False, f"Tidak ada ack untuk {verb}. Periksa kabel USB.",
                               ("timeout", verb))
                return
            except Exception as exc:
                self.done.emit(tag, False, f"Port serial error: {exc}", ("io", verb))
                self._close(f"Port serial error: {exc}", bye=False)
                return
            if code:
                self.done.emit(tag, False, f"{verb} ditolak: {ACK_NAMES.get(code, code)} {detail}".strip(),
                               ("rejected", verb))
                return
        self.done.emit(tag, True, "", None)

    def _stop(self, tag, verb):
        link = self.link
        if not link or not link.alive:
            self.done.emit(tag, False, "Hubungkan Arduino Due.", ("offline", verb))
            return
        try:
            code, detail = link.command(verb)
        except Exception as exc:
            kind = "timeout" if isinstance(exc, TimeoutError) else "io"
            self.done.emit(tag, False, STOP_LOST, (kind, verb))
            self._close(STOP_LOST, bye=False)
            return
        message = "" if not code else f"{verb} ditolak: {ACK_NAMES.get(code, code)} {detail}".strip()
        self.done.emit(tag, not code, message, ("rejected", verb) if code else None)

    def _close(self, reason, bye=True):
        link, self.link = self.link, None
        if link:
            if bye and link.alive:
                try:
                    link.command("BYE")
                except Exception:
                    pass
            link.close()
            self.linkDown.emit(reason)
