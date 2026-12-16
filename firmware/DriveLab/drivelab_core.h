// PENS DriveLab D1 - logika supervisor (state, perintah, fault, ramp).
// Tidak bergantung pada Arduino. Perangkat keras hanya disentuh di D1_probe.ino.
#pragma once
#include "drivelab_proto.h"
#include <math.h>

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
enum Fault : uint8_t { FLT_NONE = 0, FLT_COMM = 1, FLT_OVERSPEED = 2, FLT_STALL, FLT_CURRENT, FLT_LOW, FLT_HIGH, FLT_SIGN, FLT_REV, FLT_LATE };
enum AckCode : uint8_t {
  ACK_OK = 0, ACK_UNKNOWN_VERB = 2, ACK_BAD_ARG = 3, ACK_OUT_OF_RANGE = 4,
  ACK_WRONG_STATE = 5, ACK_LOCKED = 6, ACK_FAULT_ACTIVE = 7, ACK_NO_SESSION = 8
};
enum EventKind : uint8_t { EV_STATE, EV_FAULT };

inline const char* faultName(uint8_t f) {
  switch (f) {
    case FLT_COMM: return "COMM";
    case FLT_OVERSPEED: return "OVERSPEED";
    case FLT_STALL: return "STALL"; case FLT_CURRENT: return "OVERCURRENT";
    case FLT_LOW: return "UNDERVOLT"; case FLT_HIGH: return "OVERVOLT";
    case FLT_SIGN: return "ENC_SIGN"; case FLT_REV: return "REV_TIMEOUT";
    case FLT_LATE: return "OVERRUN"; default: return "NONE";
  }
}

// Konstanta kalibrasi. Volatil: dikirim PC lewat CAL setelah HELLO.
struct Cal {
  int32_t  cpr        = 800;        // count per putaran [V], diverifikasi di G3
  int8_t   esign      = -1;          // +1 bila CW menaikkan count [V], G3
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
  uint8_t mode=0, phase=0;
  int sp=0, tf=60, spr=1000, limit=150, currentLimit=0;
  float activeSp=0, kp=0.5f, ki=0, kd=0;
  bool testing=false, aw=true, clamped=false;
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

  int32_t speed10() const {return rpm10_;}
  void onHeartbeat(uint32_t nowMs) { if (remote) hbMs_ = nowMs; }

  // D26 menghentikan langsung. Saat remote, tahan START/BEGIN yang masih
  // dalam perjalanan sampai PC membalas STOP dan tombol telah dilepas.
  void localStop(bool pressed) {
    stopHeld_ = pressed;
    if (pressed) {
      waitRemoteStop_ = remote;
      beginStop();
    }
  }

  // Langkah kontrol, dipanggil sekali per tick setelah pengukuran.
  void tick(uint32_t nowMs, int32_t rpm10Raw, float volts=24, float ampsMa=0, bool late=false, float dt=.02f) {
    rpm10_ = rpm10Raw;
    spChgOut = cmdChanged_;
    cmdChanged_ = false;

    if (st != ST_FAULT) {
      int32_t a = rpm10Raw < 0 ? -rpm10Raw : rpm10Raw;
      if (remote && (uint32_t)(nowMs - hbMs_) > HEARTBEAT_MS) raise(FLT_COMM);
      else if (a > (int32_t)cal.ovsRpm * 10) raise(FLT_OVERSPEED);
    }

    const float pv=(dir ? -rpm10Raw : rpm10Raw)/10.f;
    const bool driving=(st==ST_RUNNING || st==ST_TUNING) && !stopping;
    lowVoltage=volts<18; highVoltage=volts>26;
    highCurrent=currentLimit && fabsf(ampsMa)>currentLimit;
    if (st!=ST_FAULT) {
      if (sustained(late, lateN, 3)) raise(FLT_LATE);
      else if (sustained(driving && lowVoltage, lowN, 10)) raise(FLT_LOW);
      else if (sustained(driving && highVoltage, highN, 10)) raise(FLT_HIGH);
      else if (sustained(highCurrent && driving, currentN, 10)) raise(FLT_CURRENT);
      else if (sustained(driving && u10>0 && pv < -50, signN, 10)) raise(FLT_SIGN);
      else if (sustained(driving && nowMs-startMs>=1500 && u10>=(limit*4/5<300?limit*4/5:300) && u10>0 && fabsf(pv)<20, stallN, 50)) raise(FLT_STALL);
    }
    switch (st) {
      case ST_REVERSING:
        u10=approach(u10,0,RAMP_STEP10);
        if (nowMs-revMs>=5000) raise(FLT_REV);
        else if (sustained(!u10 && fabsf(pv)<30, quietN, 15)) {
          dir=pendingDir; startControl(nowMs); setState(ST_RUNNING);
        }
        break;
      case ST_RUNNING:
      case ST_TUNING:
        if (stopping) {
          u10=approach(u10,0,RAMP_STEP10);
          activeSp=fmaxf(0,activeSp-spr*dt);
          if (!u10) { stopping=false; activeSp=0; setState(ST_IDLE); }
        } else {
          if (testing || !startRamp_) activeSp=sp;
          else activeSp=fminf(sp,activeSp+spr*dt);
          int target=mode ? control(pv,dt) : uCmd10_;
          u10=startRamp_ && !testing ? approach(u10,target,RAMP_STEP10) : target;
          if (u10==target && (!mode || activeSp>=sp)) startRamp_=false;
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
      waitRemoteStop_ = false;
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
      if (!strcmp(verb,"STOP")) waitRemoteStop_ = false;
      beginStop();
      return ok();
    }
    if (!remote) return err(ACK_LOCKED,nullptr);
    if (st==ST_FAULT && strcmp(verb,"CLEAR")) return err(ACK_FAULT_ACTIVE,nullptr);
    if ((stopHeld_ || waitRemoteStop_) &&
        (!strcmp(verb,"START") || (!strcmp(verb,"TEST") && n>0 && !strcmp(args[0],"BEGIN"))))
      return err(ACK_LOCKED,"LOCAL_STOP");
    if (!strcmp(verb,"TEST")) {
      if (n==2 && !strcmp(args[0],"BEGIN")) {
        bool id=!strcmp(args[1],"ID");
        if (!id && strcmp(args[1],"BENCH")) return err(ACK_BAD_ARG,nullptr);
        if (st!=ST_IDLE || (id && mode)) return err(ACK_WRONG_STATE,nullptr);
        testing=true; phase=1; startControl(nowMs); setState(id?ST_TUNING:ST_RUNNING); return ok();
      }
      long v;
      if (testing && n==2 && !strcmp(args[0],"PHASE") && parseInt(args[1],v) && v>=0 && v<=3) {
        phase=v; return ok();
      }
      if (n==1 && !strcmp(args[0],"END")) {beginStop(); return ok();}
      return err(ACK_BAD_ARG,nullptr);
    }
    if (testing && strcmp(verb,"PWM") && strcmp(verb,"SP")) return err(ACK_LOCKED,nullptr);
    if (!strcmp(verb,"GAINS")) {
      float p,i,d;
      if (n!=3 || !parseFloat(args[0],p) || !parseFloat(args[1],i) || !parseFloat(args[2],d)
          || !isfinite(p) || !isfinite(i) || !isfinite(d) || p<0 || p>10 || i<0 || i>100 || d<0 || d>5)
        return err(ACK_OUT_OF_RANGE,"GAINS");
      kp=p; ki=i; kd=d; statusDirty=true; return ok();
    }
    if (!strcmp(verb,"MODE") || !strcmp(verb,"SP") || !strcmp(verb,"TF") || !strcmp(verb,"SPR") || !strcmp(verb,"AW")) {
      long v;
      if (n!=1 || !parseInt(args[0],v)) return err(ACK_BAD_ARG,nullptr);
      if (!strcmp(verb,"MODE") && v>=0 && v<=4) {
        if (mode!=v) {
          float pv=(dir?-rpm10_:rpm10_)/10.f;
          integral=(!mode && (v==2 || v==4) && st==ST_RUNNING) ? u10/10.f-kp*(sp-pv)/40.f : 0;
          mode=v; lastPv=pv; deriv=0; if (!v) uCmd10_=u10;
        }
      } else if (!strcmp(verb,"SP") && v>=0 && v<=3500) {sp=v;cmdChanged_=true;}
      else if (!strcmp(verb,"TF") && v>=20 && v<=500) tf=v;
      else if (!strcmp(verb,"SPR") && v>=1 && v<=20000) spr=v;
      else if (!strcmp(verb,"AW") && (v==0 || v==1)) aw=v;
      else return err(ACK_OUT_OF_RANGE,nullptr);
      statusDirty=true; return ok();
    }
    if (!strcmp(verb, "START")) {
      if (st == ST_FAULT) return err(ACK_FAULT_ACTIVE, nullptr);
      if (st == ST_RUNNING) return stopping ? err(ACK_WRONG_STATE, "STOPPING") : ok();
      if (st!=ST_IDLE) return err(ACK_WRONG_STATE,nullptr);
      startControl(nowMs); setState(ST_RUNNING);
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
      if (st==ST_REVERSING && v==pendingDir) return ok();
      if (stopping || st==ST_REVERSING) return err(ACK_WRONG_STATE,nullptr);
      if (st==ST_RUNNING && v!=dir) {pendingDir=v; revMs=nowMs; quietN=0; setState(ST_REVERSING); return ok();}
      if (st==ST_IDLE && v!=dir && labs(rpm10_)>=CLEAR_RPM10) return err(ACK_WRONG_STATE,"MOVING");
      if ((uint8_t)v == dir) return ok();
      if (st != ST_IDLE) return err(ACK_WRONG_STATE, "STOP_FIRST");   // reversing ada di D2
      dir = (uint8_t)v;
      statusDirty = true;
      return ok();
    }
    if (!strcmp(verb, "PWM")) {
      long v;
      if (n < 1 || !parseInt(args[0], v)) return err(ACK_BAD_ARG, nullptr);
      if (mode) return err(ACK_WRONG_STATE,"OL_ONLY");
      if (v < 0 || v > limit) return err(ACK_OUT_OF_RANGE, "0..UMAX");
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
      if ((fault==FLT_LOW && lowVoltage) || (fault==FLT_HIGH && highVoltage) || (fault==FLT_CURRENT && highCurrent)) return err(ACK_WRONG_STATE,"CAUSE_ACTIVE");
      fault = FLT_NONE;
      setState(ST_IDLE);
      return ok();
    }
    if (strcmp(verb,"CAL")) return err(ACK_UNKNOWN_VERB,nullptr);
    // CAL,<kunci>,<nilai>
    if (n < 2) return err(ACK_BAD_ARG, nullptr);
    const char* k = args[0];
    // D2.1: UMAX juga saat RUNNING. Batas turun langsung memotong duty (control/uCmd10_).
    if (st != ST_IDLE && !(st == ST_RUNNING && !strcmp(k, "UMAX"))) return err(ACK_WRONG_STATE, "IDLE_ONLY");
    long iv; float fv;
    if (!strcmp(k,"UMAX") || !strcmp(k,"ILIM")) {
      if (!parseInt(args[1],iv) || iv<0) return err(ACK_BAD_ARG,nullptr);
      if (!strcmp(k,"UMAX") && iv<=1000) {
        limit=iv;
        // Ramp dan MODE -> OL memakai u10 sebelum tick berikutnya.
        if (u10>limit) u10=limit;
        if (uCmd10_>limit) uCmd10_=limit;
      }
      else if (!strcmp(k,"ILIM") && iv<=50000) currentLimit=iv;
      else return err(ACK_OUT_OF_RANGE,nullptr);
    } else if (!strcmp(k, "CPR")) {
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
  bool stopHeld_ = false, waitRemoteStop_ = false;
  uint32_t revMs=0,startMs=0;
  uint8_t pendingDir=0, quietN=0, signN=0, stallN=0, currentN=0, lowN=0, highN=0, lateN=0;
  bool lowVoltage=false, highVoltage=false, highCurrent=false;
  float integral=0,deriv=0,lastPv=0;
  static bool sustained(bool condition,uint8_t &count,uint8_t threshold) {
    if (!condition) count=0;
    else if (count<threshold) ++count;
    return count>=threshold;
  }
  void startControl(uint32_t now) {
    startMs=now; startRamp_=true; stopping=false; activeSp=0;
    integral=0; deriv=0; lastPv=(dir?-rpm10_:rpm10_)/10.f;
  }
  int control(float pv,float dt) {
    float e=(activeSp-pv)/40.f;
    deriv+=( (pv-lastPv)/(40.f*dt)-deriv )*dt/(tf*.001f+dt);
    lastPv=pv;
    const float pd=kp*e-((mode==3 || mode==4)?kd*deriv:0);
    const float delta=(mode==2 || mode==4)?ki*e*dt:0;
    const float proposed=pd+integral+delta;
    clamped=aw && ((proposed>limit/10.f && delta>0) || (proposed<0 && delta<0));
    if (!clamped) integral+=delta;
    return (int)(.5f+fmaxf(0,fminf(limit,(pd+integral)*10)));
  }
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
    testing=false; phase=0; activeSp=0; fault = f;
    stopping = false;
    startRamp_ = false;
    if (f == FLT_COMM) remote = false;
    push(EV_FAULT, (uint8_t)f);
    setState(ST_FAULT);
    statusDirty = true;
  }

  void beginStop() {
    testing=false; phase=0;
    if (st==ST_TUNING || st==ST_REVERSING) setState(ST_RUNNING);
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
