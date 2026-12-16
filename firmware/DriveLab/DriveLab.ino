#define ENCODER_OPTIMIZE_INTERRUPTS
#include <Encoder.h>
#ifdef ARDUINO
#include <LiquidCrystal.h>
LiquidCrystal lcd(8,9,4,5,6,7);
Encoder knob(24,25);
#endif
#include "drivelab_core.h"

using namespace dl;

static const char FW_VERSION[] = "D2.1";

// ---------- Pin (sketsa praktikum, [F]) ----------
static const uint8_t PIN_DIR   = 2;
static const uint8_t PIN_PWM   = 3;
static const uint8_t PIN_ENC_A = 50;
static const uint8_t PIN_ENC_B = 52;
static const uint8_t PIN_VSENS = A10;
static const uint8_t PIN_ISENS = A11;

static const uint16_t SP_MAX_RPM  = 3500;
static const uint16_t RPM_REF     = 4000;
static const uint8_t  ADC_OVERSAMPLE = 8;

Encoder   motorEnc(PIN_ENC_A, PIN_ENC_B);
Core      core;
FrameParser parser;
OutQueue  outq;

static uint32_t bootId      = 0;
static uint32_t nextTickUs  = 0;
static uint32_t lastTickUs  = 0;
static int32_t  lastCount   = 0;
static uint32_t txFreeAtUs  = 0;     // saat UART diperkirakan selesai mengirim frame terakhir
static uint16_t seqF = 0, seqS = 0, seqE = 0;
static uint8_t  tickInSec   = 0;
static bool     fastDropped = false; // frame F terakhir dibuang, dilaporkan lewat DROP_PREV
static bool     lateThisTick = false;
static PwmMeter pwmMeter;            // diisi ISR tepi D3 (D2.1)
static uint8_t  lastPwm     = 0;     // nilai analogWrite terakhir di D3
static uint8_t  pwmTicks    = 0;
static const uint8_t PWM_REPORT_TICKS = 5;   // frame W tiap 100 ms

// ---------- Output driver ----------
static void driveWrite(uint8_t dir, int16_t u10) {
  DriveOut o = mapDrive(dir, u10);
  digitalWrite(PIN_DIR, o.dirHigh ? HIGH : LOW);
  analogWrite(PIN_PWM, o.pwm);
  lastPwm = o.pwm;
}

// ---------- Pembacaan PWM (D2.1) ----------
// Level pin dibaca dari register PIO. Di SAM3X register ini dan interrupt perubahan
// tetap bekerja saat pin dipegang timer (TIOA7), jadi tidak perlu kabel tambahan.
// digitalRead tidak dipakai: untuk pin analog ia bisa memanggil pinMode(INPUT).
static inline bool pwmPinHigh() {
#ifdef ARDUINO
  return (g_APinDescription[PIN_PWM].pPort->PIO_PDSR & g_APinDescription[PIN_PWM].ulPin) != 0;
#else
  return false;
#endif
}

static void pwmEdge() { pwmMeter.edge(micros(), pwmPinHigh()); }

static void sendW() {
  uint16_t n; uint32_t periodUs, highUs;
  noInterrupts();
  pwmMeter.take(n, periodUs, highUs);
  bool level = pwmPinHigh();
  interrupts();
  char p[MAX_FRAME];
  // W,n,period_us,high_us,level,pwm: rata-rata n siklus utuh dalam 100 ms terakhir.
  snprintf(p, sizeof p, "W,%u,%lu,%lu,%u,%u", (unsigned)n, (unsigned long)periodUs,
           (unsigned long)highUs, (unsigned)level, (unsigned)lastPwm);
  outq.pushFrame(p, true);           // boleh dibuang bila antrean penuh, tidak memengaruhi DROP_PREV
}

// ---------- ADC ----------
static float adcMv(uint8_t pin) {
  uint32_t sum = 0;
  for (uint8_t i = 0; i < ADC_OVERSAMPLE; ++i) sum += analogRead(pin);
  return ((float)sum / ADC_OVERSAMPLE) * 3300.0f / 4095.0f;
}

// ---------- Pengiriman ----------
static void enqueue(const char* payload, bool fast) { outq.pushFrame(payload, fast); }

static void sendI() {
  char p[MAX_FRAME];
  snprintf(p, sizeof p, "I,PDL,%u,%s,%lu,%lu,%ld,%u,%u,%u",
           (unsigned)PROTO_VERSION, FW_VERSION, (unsigned long)bootId, (unsigned long)micros(),
           (long)core.cal.cpr, (unsigned)SP_MAX_RPM, (unsigned)RPM_REF, (unsigned)(TS_US / 1000));
  enqueue(p, false);
}

// Batas atas penghitung di frame S supaya frame tidak pernah melebihi MAX_FRAME.
static unsigned long capU(unsigned long v, unsigned long maxv) { return v > maxv ? maxv : v; }

static void sendS() {
  char p[MAX_FRAME];
  snprintf(p, sizeof p, "S,%u,%lu,%u,%u,%u,%u,%u,%.4f,%.4f,%.4f,%d,%d,%u,%u,%u,%ld,%lu,%lu,%lu,%lu,%lu",
           (unsigned)seqS++, (unsigned long)millis(), (unsigned)core.st, (unsigned)core.fault,
           (unsigned)core.mode, (unsigned)core.dir, core.remote ? 1u : 0u, core.kp,core.ki,core.kd,core.tf,core.spr,(unsigned)core.aw,
           (unsigned)SP_MAX_RPM, (unsigned)RPM_REF, (long)core.cal.cpr,
           capU(core.tmaxUs, 999999UL), capU(core.ovr, 99999UL), capU(outq.dropped(), 99999UL),
           capU(core.rxerr, 99999UL), (unsigned long)bootId);
  enqueue(p, false);
  core.statusDirty = false;
}

static void sendE(const char* name, const char* arg) {
  char p[MAX_FRAME];
  snprintf(p, sizeof p, "E,%u,%s,%s", (unsigned)seqE++, name, arg);
  enqueue(p, false);
}

static void drainEvents() {
  Event e;
  while (core.popEvent(e)) {
    char a[12];
    if (e.kind == EV_STATE) { snprintf(a, sizeof a, "%u", (unsigned)e.arg); sendE("STATE", a); }
    else                    { sendE("FAULT", faultName(e.arg)); }
  }
}

static void sendAck(uint32_t id, const Ack& a) {
  char p[MAX_FRAME];
  if (a.detail) snprintf(p, sizeof p, "A,%lu,%s,%u,%s", (unsigned long)id, a.code ? "ERR" : "OK", (unsigned)a.code, a.detail);
  else          snprintf(p, sizeof p, "A,%lu,%s,%u",    (unsigned long)id, a.code ? "ERR" : "OK", (unsigned)a.code);
  enqueue(p, false);
}

// Satu frame per iterasi loop, dan hanya bila UART sudah kosong, sehingga Serial.write tidak memblok.
static void sendOne() {
  if (outq.empty()) return;
  if ((int32_t)(micros() - txFreeAtUs) < 0) return;
  const OutQueue::Slot& s = outq.front();
  Serial.write((const uint8_t*)s.b, s.n);
  txFreeAtUs = micros() + (uint32_t)s.n * 90u + 200u;   // 10 bit per byte pada 115200 baud, dengan margin
  outq.pop();
}

// ---------- Perintah masuk ----------
static void handleFrame(char* payload) {
  char* f[10];
  int n = splitFields(payload, f, 10);
  if (!strcmp(f[0], "H")) { core.onHeartbeat(millis()); return; }
  if (!strcmp(f[0], "C") && n >= 3) {
    long id;
    if (!parseInt(f[1], id) || id < 0) { ++core.rxerr; return; }
    static long lastId=-1;
    static Ack previous;
    const bool hello=!strcmp(f[2],"HELLO");
    Ack a=(!hello && id==lastId) ? previous : core.onCommand(millis(),f[2],f+3,n-3);
    lastId=id; previous=a;
    sendAck((uint32_t)id, a);
    if (a.sendI) sendI();
    if (a.sendS) sendS();
    drainEvents();
    return;
  }
  ++core.rxerr;
}

static void pollSerial() {
  for (uint8_t i = 0; i < 64 && Serial.available(); ++i) {
    FrameParser::Result r = parser.feed((uint8_t)Serial.read());
    if (r == FrameParser::OK) handleFrame(parser.payload());
    else if (r == FrameParser::BAD) ++core.rxerr;
  }
}

// ---------- Langkah kontrol ----------
static void controlTick() {
  uint32_t schedUs = nextTickUs;
  uint32_t nowUs = micros();
  uint32_t late = nowUs - schedUs;
  if (late > core.tmaxUs) core.tmaxUs = late;
  lateThisTick = late > LATE_US;
  if (lateThisTick) ++core.ovr;

  nextTickUs += TS_US;
  if ((int32_t)(nowUs - nextTickUs) >= 0) nextTickUs = nowUs + TS_US;   // tick terlewat: sinkron ulang

  // count dan waktu dibaca atomik
  noInterrupts();
  int32_t cnt = motorEnc.read();
  uint32_t t = micros();
  interrupts();

  int32_t dcnt = (int32_t)(((uint32_t)cnt - (uint32_t)lastCount) * (uint32_t)core.cal.esign);
  uint32_t dt = t - lastTickUs;
  lastCount = cnt;
  lastTickUs = t;

  int32_t rpm10 = rpm10From(dcnt, core.cal.cpr, dt);          // positif = CW


  float vMv = adcMv(PIN_VSENS) * core.cal.vk;
  float iMa = (adcMv(PIN_ISENS) - core.cal.ioffMv) / core.cal.isensMvA * 1000.0f;

  core.tick(millis(),rpm10,vMv/1000.f,iMa,lateThisTick,dt ? dt*1e-6f : .02f);
  driveWrite(core.dir,core.u10);
  int32_t pv10 = core.dir == 0 ? rpm10 : -rpm10;              // PV searah arah terpilih
  uint16_t fl=(core.phase<<6) | (core.testing?16:0) | (core.clamped?4:0);
  if (core.u10 >= core.limit) fl |= 1u << 0;                     // SAT_HI
  if (core.st == ST_RUNNING && core.u10 == 0) fl |= 1u << 1;  // SAT_LO
  if (core.remote) fl |= 1u << 3;                             // REMOTE
  if (core.stopping) fl |= 1u << 5;                           // STOPPING
  if (core.spChgOut) fl |= 1u << 8;                           // SP_CHG
  if (lateThisTick) fl |= 1u << 9;                            // OVERRUN
  if (fastDropped) fl |= 1u << 10;                            // DROP_PREV
  fastDropped = false;

  char p[MAX_FRAME];
  snprintf(p, sizeof p, "F,%u,%lu,%u,%u,%u,%d,%ld,%ld,%ld,%u,%ld,%ld,%u",
           (unsigned)seqF++, (unsigned long)t, (unsigned)core.st,(unsigned)core.mode,(unsigned)core.dir,(int)(core.activeSp+.5f),
           (long)rpm10, (long)pv10, (long)dcnt, (unsigned)core.u10,
           (long)(vMv + (vMv >= 0 ? 0.5f : -0.5f)), (long)(iMa + (iMa >= 0 ? 0.5f : -0.5f)), (unsigned)fl);
  if (!outq.pushFrame(p, true)) fastDropped = true;
  if (++pwmTicks >= PWM_REPORT_TICKS) { pwmTicks = 0; sendW(); }

  drainEvents();
  if (++tickInSec >= 50) { tickInSec = 0; core.statusDirty = true; }
  if (core.statusDirty) sendS();
}

#ifdef ARDUINO
// Local rotary control. The keypad A0 is physically isolated on this rig.
static void localUI() {
  static long lastKnob=0;
  static uint32_t pressedAt=0, refreshed=0;
  static bool down=false, wasRunning=false, held=false;
  static int duty=0;
  static Debounce button;            // D26 + pull-up internal: saring derau motor (D2.1)
  uint32_t now=millis();
  long pos=knob.read()/4, delta=pos-lastKnob;
  lastKnob=pos;
  if (!core.remote && delta && !core.testing) {
    const char *verb=core.mode?"SP":"PWM";
    int value=core.mode?constrain(core.sp+50*delta,0L,3500L):constrain(duty+10*delta,0L,(long)core.limit);
    char buf[12]; snprintf(buf,sizeof buf,"%d",value); char *args[]={buf};
    core.remote=true; Ack a=core.onCommand(now,verb,args,1); core.remote=false;
    if (!a.code) { if (!core.mode) duty=value; sendE("PARAM","L"); }
  }
  bool pressed=button.update(digitalRead(26)==LOW, now);
  if (pressed && !down) {
    pressedAt=now; held=false; wasRunning=core.st!=ST_IDLE || core.remote;
    if (wasRunning) {
      core.localStop(true);
      sendE("STOP","L");             // sumber STOP terlihat di PC dan rekaman
    }
  }
  if (pressed && !held && !wasRunning && !core.remote && now-pressedAt>=800) {
    core.remote=true; core.onCommand(now,"START",nullptr,0); core.remote=false; held=true;
  }
  if (!pressed && down) core.localStop(false);
  down=pressed;
  if (now-refreshed>=100) {
    refreshed=now; char line[24]; bool page=(now/3000)%2;
    static bool row=false; row=!row;
    if (page) snprintf(line,sizeof line,row?"Mode %-10u":"Output %-6d/1000",row?(int)core.mode:(int)core.u10);
    else snprintf(line,sizeof line,row?"SP  %-6d RPM":"RPM %-6d    ",row?core.sp:(int)(core.speed10()/10));
    lcd.setCursor(0,row?0:1); lcd.print(line);
  }
}
#endif

void setup() {
  // Keadaan aman lebih dulu: motor berhenti.
  pinMode(PIN_DIR, OUTPUT);
  pinMode(PIN_PWM, OUTPUT);
  driveWrite(0, 0);
  attachInterrupt(digitalPinToInterrupt(PIN_PWM), pwmEdge, CHANGE);

#ifdef ARDUINO
  pinMode(26,INPUT_PULLUP); lcd.begin(16,2); pinMode(10,OUTPUT); analogWrite(10,50);
#endif
  analogReadResolution(12);
  Serial.begin(115200);

  bootId = GPBR->SYS_GPBR[0] + 1;       // register backup tetap hidup saat reset [V]; kembali ke 0 saat daya mati
  GPBR->SYS_GPBR[0] = bootId;

  lastCount = motorEnc.read();
  lastTickUs = micros();
  nextTickUs = lastTickUs + TS_US;

  sendI();
  char a[12];
  snprintf(a, sizeof a, "%lu", (unsigned long)bootId);
  sendE("BOOT", a);
}

void loop() {
  if ((int32_t)(micros() - nextTickUs) >= 0) controlTick();
  pollSerial();
  sendOne();
#ifdef ARDUINO
  localUI();
#endif
}
