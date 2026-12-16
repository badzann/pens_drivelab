"""Port serial palsu untuk uji lapisan I/O (bukan simulasi motor).

Membalas HELLO/GET dengan I dan S, mengirim frame F IDLE 50 Hz, dan bisa diatur supaya
ack perintah tertentu telat (delay) atau tidak pernah datang (silent).
"""

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from drivelab_probe import unwrap, wrap  # noqa: E402

IDENT = "I,PDL,1,D2.0,1,0,800,3500,4000,20"
STATUS = "S,1,100,0,0,2,0,1,0.5000,1.0000,0.0000,60,1000,1,3500,4000,800,82,0,0,0,1"


class FakePort:
    def __init__(self, delay=None, silent=(), ident=IDENT, stale_frames=0, reject=()):
        self.delay = dict(delay or {})
        self.silent = set(silent)
        self.reject = set(reject)
        self.frames = []  # semua byte terkirim, termasuk H dan retry
        self.state = 0
        self.i_mA = 0  # arus yang dilaporkan di frame F
        self.dr = 0  # arah yang dilaporkan di frame F
        self.u10 = 0  # duty keluaran (permil) yang dilaporkan di frame F
        self.verbs = []  # urutan perintah C yang diterima, termasuk retry
        self.ids = {}  # id perintah -> verb, urutan kedatangan pertama (tanpa retry)
        self.closed = False
        self._out = bytearray()
        self._cv = threading.Condition()
        self._seq = 0
        self._last_f = 0.0
        # stale_frames: frame F sesi lama yang masih tersisa saat port dibuka, lalu Due
        # reset (I + E,BOOT) dan seq mulai lagi dari 1. Meniru pembukaan Programming Port.
        for n in range(stale_frames):
            self._push(f"F,{40000 + n},{900000000 + n * 20000},0,2,0,0,0,0,0,0,24000,0,8")
        self._push(ident)
        if stale_frames:
            self._push("E,0,BOOT,2")

    def _push(self, payload):
        with self._cv:
            self._out += wrap(payload)
            self._cv.notify_all()

    def _frame_f(self):
        now = time.monotonic()
        if now - self._last_f >= 0.02:
            self._last_f = now
            self._seq += 1
            self._push(f"F,{self._seq % 65536},{self._seq * 20000},{self.state},2,{self.dr},0,0,0,0,{self.u10},24000,{self.i_mA},8")

    def read(self, n):
        self._frame_f()
        with self._cv:
            if not self._out:
                self._cv.wait(0.02)
            data = bytes(self._out[:n])
            del self._out[:n]
        return data

    def controls(self):
        payloads = (unwrap(raw.rstrip()) for raw in self.frames)
        return [p.split(",")[2:] for p in payloads if p and p.startswith("C,")]

    def write(self, data):
        self.frames.append(bytes(data))
        for line in data.split(b"\n"):
            payload = unwrap(line) if line else None
            if not payload or not payload.startswith("C,"):
                continue
            _, cid, verb, *_ = payload.split(",") + [""]
            self.verbs.append(verb)
            if cid not in self.ids:
                self.ids[cid] = verb
            key = " ".join(payload.split(",")[2:4]) if verb == "TEST" else verb
            if key in self.reject:
                self._push(f"A,{cid},ERR,5")
                continue
            if verb in self.silent or key in self.silent:
                continue
            wait = self.delay.get(verb, 0)
            if wait:
                threading.Timer(wait, self._reply, (cid, verb)).start()
            else:
                self._reply(cid, verb)

    def _reply(self, cid, verb):
        if self.closed:
            return
        self._push(f"A,{cid},OK,0")
        if verb in ("HELLO", "GET"):
            self._push(STATUS)

    def close(self):
        self.closed = True
