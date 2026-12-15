// PENS DriveLab D1 - logika supervisor (state, perintah, fault, ramp).
// Tidak bergantung pada Arduino. Perangkat keras hanya disentuh di D1_probe.ino.
#pragma once
#include "drivelab_proto.h"

namespace dl {

// ---------- Konstanta (nilai awal, diganti oleh data lab) ----------
constexpr uint32_t TS_US          = 20000;  // Ts = 20 ms
constexpr uint32_t HEARTBEAT_MS   = 1000;   // timeout heartbeat sesi REMOTE
constexpr int16_t  U_MAX10        = 1000;   // duty maksimum, % x 10
constexpr int16_t  RAMP_STEP10    = 20;     // 100 %/s pada Ts 20 ms (start dan stop)
constexpr int16_t  FAULT_STEP10   = 70;     // 350 %/s: dari 100% ke 0 dalam 286 ms
constexpr int32_t  CLEAR_RPM10    = 300;    // CLEAR hanya bila |RPM| < 30
constexpr uint32_t LATE_US        = 10000;  // tick terlambat > 10 ms dihitung overrun

// ---------- Enumerasi ----------
enum State : uint8_t { ST_IDLE = 0, ST_RUNNING = 1, ST_REVERSING = 2, ST_TUNING = 3, ST_FAULT = 4 };
// Kode fault di frame S. Nama di frame E.
enum Fault : uint8_t { FLT_NONE = 0, FLT_COMM = 1, FLT_OVERSPEED = 2 };
enum AckCode : uint8_t {
  ACK_OK = 0, ACK_UNKNOWN_VERB = 2, ACK_BAD_ARG = 3, ACK_OUT_OF_RANGE = 4,
  ACK_WRONG_STATE = 5, ACK_LOCKED = 6, ACK_FAULT_ACTIVE = 7, ACK_NO_SESSION = 8
};
enum EventKind : uint8_t { EV_STATE, EV_FAULT };

inline const char* faultName(uint8_t f) {
  switch (f) {
    case FLT_COMM: return "COMM";
    case FLT_OVERSPEED: return "OVERSPEED";
    default: return "NONE";
  }
}

// Konstanta kalibrasi. Volatil: dikirim PC lewat CAL setelah HELLO.
struct Cal {
  int32_t  cpr        = 800;        // count per putaran [V], diverifikasi di G3
  int8_t   esign      = 1;          // +1 bila CW menaikkan count [V], G3
  float    vk         = 10.0909f;   // (30k + 3,3k) / 3,3k [H]
  float    ioffMv     = 1640.32f;   // offset ACS712 pada 0 A [H], G3
  float    isensMvA   = 122.1f;     // 185 mV/A x 3,3/5 [H], G3
  uint16_t ovsRpm     = 4025;       // batas OVERSPEED = 1,15 x SP_MAX [H]
};

struct Ack {
  uint8_t     code;
  const char* detail;   // tanpa koma, atau nullptr
  bool        sendI;
  bool        sendS;
};

struct Event { EventKind kind; uint8_t arg; };

// Pemetaan u dan arah ke pin driver (kode praktikum, diverifikasi di G2 [V]).
//   CW : DIR = HIGH, PWM = 255 - duty
//   CCW: DIR = LOW,  PWM = duty
//   Henti (u = 0): DIR = LOW, PWM = 0
struct DriveOut { uint8_t dirHigh; uint8_t pwm; };
inline DriveOut mapDrive(uint8_t dir, int16_t u10) {
  if (u10 < 0) u10 = 0;
  if (u10 > U_MAX10) u10 = U_MAX10;
  int duty = (u10 * 255 + 500) / 1000;
  if (duty <= 0) return DriveOut{0, 0};
  if (dir == 0) return DriveOut{1, (uint8_t)(255 - duty)};
  return DriveOut{0, (uint8_t)duty};
}

class Core {
 public:
  // ----- state yang dibaca glue untuk telemetri -----
  State    st = ST_IDLE;
  Fault    fault = FLT_NONE;
  uint8_t  dir = 0;               // 0 Forward (CW), 1 Reverse (CCW)
  bool     remote = false;
  bool     stopping = false;      // fase ramp turun di dalam RUNNING (flag b5)
  int16_t  u10 = 0;               // output aktual, % x 10
  bool     spChgOut = false;      // flag b8 untuk tick ini
  bool     statusDirty = true;
  Cal      cal;
  // diagnostik
  uint32_t ovr = 0, rxerr = 0, tmaxUs = 0;

  // ----- event keluar (dikuras oleh glue) -----
  bool popEvent(Event& e) {
    if (evN_ == 0) return false;
    e = ev_[evHead_];
    evHead_ = (evHead_ + 1) % kEv;
    --evN_;
    return true;
  }

  void onHeartbeat(uint32_t nowMs) { if (remote) hbMs_ = nowMs; }

  // Langkah kontrol, dipanggil sekali per tick setelah pengukuran.
  void tick(uint32_t nowMs, int32_t rpm10Raw) {
    rpm10_ = rpm10Raw;
    spChgOut = cmdChanged_;
    cmdChanged_ = false;

    if (st != ST_FAULT) {
      int32_t a = rpm10Raw < 0 ? -rpm10Raw : rpm10Raw;
      if (remote && (uint32_t)(nowMs - hbMs_) > HEARTBEAT_MS) raise(FLT_COMM);
      else if (a > (int32_t)cal.ovsRpm * 10) raise(FLT_OVERSPEED);
    }

    switch (st) {
      case ST_RUNNING:
        if (stopping) {
          u10 = approach(u10, 0, RAMP_STEP10);
          if (u10 == 0) { stopping = false; setState(ST_IDLE); }
        } else if (startRamp_) {
          u10 = approach(u10, uCmd10_, RAMP_STEP10);
          if (u10 == uCmd10_) startRamp_ = false;
        } else {
          u10 = uCmd10_;           // OL: perubahan u langsung berlaku
        }
        break;
      case ST_FAULT:
        u10 = approach(u10, 0, FAULT_STEP10);
        break;
      default:
        u10 = 0;
        break;
    }
  }

  // Satu perintah C. verb dan args sudah dipecah oleh pemanggil.
  Ack onCommand(uint32_t nowMs, const char* verb, char** args, int n) {
    // --- selalu diterima ---
    if (!strcmp(verb, "HELLO")) {
      long v;
      if (n < 1 || !parseInt(args[0], v)) return err(ACK_BAD_ARG, "VER");
      if (v != PROTO_VERSION) return err(ACK_OUT_OF_RANGE, "VER_1");
      remote = true;
      hbMs_ = nowMs;
      statusDirty = true;
      Ack a = ok(); a.sendI = true; a.sendS = true;
      return a;
    }
    if (!strcmp(verb, "BYE")) {
      remote = false;
      beginStop();
      statusDirty = true;
      return ok();
    }
    if (!strcmp(verb, "GET")) {
      if (n < 1 || (strcmp(args[0], "PARAMS") && strcmp(args[0], "STATUS"))) return err(ACK_BAD_ARG, "PARAMS_STATUS");
      Ack a = ok(); a.sendS = true;
      return a;
    }
    if (!strcmp(verb, "STOP") || !strcmp(verb, "ABORT")) {
      beginStop();
      return ok();
    }
    // --- verb protokol v1 yang belum ada di D1 ---
    if (!strcmp(verb, "SP") || !strcmp(verb, "MODE") || !strcmp(verb, "GAINS") ||
        !strcmp(verb, "TF") || !strcmp(verb, "SPR") || !strcmp(verb, "AW") || !strcmp(verb, "TEST"))
      return err(ACK_UNKNOWN_VERB, "NOT_IN_D1");

    bool known = !strcmp(verb, "START") || !strcmp(verb, "DIR") || !strcmp(verb, "PWM") ||
                 !strcmp(verb, "CLEAR") || !strcmp(verb, "CAL");
    if (!known) return err(ACK_UNKNOWN_VERB, nullptr);
    if (!remote) return err(ACK_LOCKED, nullptr);

    if (!strcmp(verb, "START")) {
      if (st == ST_FAULT) return err(ACK_FAULT_ACTIVE, nullptr);
      if (st == ST_RUNNING) return stopping ? err(ACK_WRONG_STATE, "STOPPING") : ok();
      setState(ST_RUNNING);
      stopping = false;
      startRamp_ = true;
      cmdChanged_ = true;
      return ok();
    }
    if (!strcmp(verb, "DIR")) {
      long v;
      if (n < 1 || !parseInt(args[0], v)) return err(ACK_BAD_ARG, nullptr);
      if (v != 0 && v != 1) return err(ACK_OUT_OF_RANGE, "0..1");
      if (st == ST_FAULT) return err(ACK_FAULT_ACTIVE, nullptr);
      if ((uint8_t)v == dir) return ok();
      if (st != ST_IDLE) return err(ACK_WRONG_STATE, "STOP_FIRST");   // reversing ada di D2
      dir = (uint8_t)v;
      statusDirty = true;
      return ok();
    }
    if (!strcmp(verb, "PWM")) {
      long v;
      if (n < 1 || !parseInt(args[0], v)) return err(ACK_BAD_ARG, nullptr);
      if (v < 0 || v > U_MAX10) return err(ACK_OUT_OF_RANGE, "0..1000");
      if (st == ST_FAULT) return err(ACK_FAULT_ACTIVE, nullptr);
      uCmd10_ = (int16_t)v;
      cmdChanged_ = true;
      return ok();
    }
    if (!strcmp(verb, "CLEAR")) {
      if (st != ST_FAULT) return ok();
      int32_t a = rpm10_ < 0 ? -rpm10_ : rpm10_;
      if (u10 != 0 || a >= CLEAR_RPM10) return err(ACK_WRONG_STATE, "NOT_STOPPED");
      if (fault == FLT_OVERSPEED && a >= (int32_t)cal.ovsRpm * 10) return err(ACK_WRONG_STATE, "CAUSE_ACTIVE");
      if (fault == FLT_COMM && !remote) return err(ACK_WRONG_STATE, "CAUSE_ACTIVE");
      fault = FLT_NONE;
      setState(ST_IDLE);
      return ok();
    }
    // CAL,<kunci>,<nilai>
    if (n < 2) return err(ACK_BAD_ARG, nullptr);
    if (st != ST_IDLE) return err(ACK_WRONG_STATE, "IDLE_ONLY");
    const char* k = args[0];
    long iv; float fv;
    if (!strcmp(k, "CPR")) {
      if (!parseInt(args[1], iv)) return err(ACK_BAD_ARG, nullptr);
      if (iv < 100 || iv > 20000) return err(ACK_OUT_OF_RANGE, "100..20000");
      cal.cpr = iv;
    } else if (!strcmp(k, "ESIGN")) {
      if (!parseInt(args[1], iv)) return err(ACK_BAD_ARG, nullptr);
      if (iv != 1 && iv != -1) return err(ACK_OUT_OF_RANGE, "-1_or_1");
      cal.esign = (int8_t)iv;
    } else if (!strcmp(k, "VK")) {
      if (!parseFloat(args[1], fv)) return err(ACK_BAD_ARG, nullptr);
      if (fv < 1.0f || fv > 50.0f) return err(ACK_OUT_OF_RANGE, "1..50");
      cal.vk = fv;
    } else if (!strcmp(k, "IOFF")) {
      if (!parseFloat(args[1], fv)) return err(ACK_BAD_ARG, nullptr);
      if (fv < 0.0f || fv > 3300.0f) return err(ACK_OUT_OF_RANGE, "0..3300");
      cal.ioffMv = fv;
    } else if (!strcmp(k, "ISENS")) {
      if (!parseFloat(args[1], fv)) return err(ACK_BAD_ARG, nullptr);
      if (fv < 10.0f || fv > 1000.0f) return err(ACK_OUT_OF_RANGE, "10..1000");
      cal.isensMvA = fv;
    } else if (!strcmp(k, "OVS")) {
      if (!parseInt(args[1], iv)) return err(ACK_BAD_ARG, nullptr);
      if (iv < 500 || iv > 6000) return err(ACK_OUT_OF_RANGE, "500..6000");
      cal.ovsRpm = (uint16_t)iv;
    } else {
      return err(ACK_BAD_ARG, "KEY");
    }
    statusDirty = true;
    return ok();
  }

 private:
  static constexpr uint8_t kEv = 8;

  static Ack ok() { return Ack{ACK_OK, nullptr, false, false}; }
  static Ack err(uint8_t c, const char* d) { return Ack{c, d, false, false}; }

  static int16_t approach(int16_t cur, int16_t target, int16_t step) {
    if (cur < target) { cur += step; if (cur > target) cur = target; }
    else if (cur > target) { cur -= step; if (cur < target) cur = target; }
    return cur;
  }

  void push(EventKind k, uint8_t a) {
    if (evN_ >= kEv) return;                       // event hilang bila penuh, tidak memblok
    ev_[(evHead_ + evN_) % kEv] = Event{k, a};
    ++evN_;
  }

  void setState(State s) {
    if (s == st) return;
    st = s;
    statusDirty = true;
    push(EV_STATE, (uint8_t)s);
  }

  void raise(Fault f) {
    fault = f;
    stopping = false;
    startRamp_ = false;
    if (f == FLT_COMM) remote = false;
    push(EV_FAULT, (uint8_t)f);
    setState(ST_FAULT);
    statusDirty = true;
  }

  void beginStop() {
    if (st == ST_RUNNING && !stopping) { stopping = true; startRamp_ = false; }
    cmdChanged_ = true;
    statusDirty = true;
  }

  int16_t  uCmd10_ = 0;
  bool     startRamp_ = false;
  bool     cmdChanged_ = false;
  uint32_t hbMs_ = 0;
  int32_t  rpm10_ = 0;
  Event    ev_[kEv];
  uint8_t  evHead_ = 0, evN_ = 0;
};

}  // namespace dl
