// Arduino palsu untuk menjalankan D1_probe.ino apa adanya di PC.
// Waktu = jam dinding. Serial = stdin/stdout. Motor = plant orde-1 yang membaca pin DIR/PWM.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <math.h>
#include <time.h>
#include <unistd.h>
#include <fcntl.h>
#include <poll.h>

#define HIGH 1
#define LOW 0
#define OUTPUT 1
#define A10 10
#define A11 11
typedef uint8_t byte;

#ifdef DRIVELAB_D2_FIXTURE
static uint32_t fixtureUs=0;
static inline uint32_t micros() { return fixtureUs; }
#else
static inline uint32_t micros() {
  struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
  uint64_t now=(uint64_t)ts.tv_sec*1000000ULL+ts.tv_nsec/1000;
  static uint64_t first=now; return (uint32_t)(now-first);
}
#endif
static inline uint32_t millis() { return micros() / 1000; }
static inline void noInterrupts() {}
static inline void interrupts() {}

// ---- motor simulasi ----
struct SimMotor {
  int dirPin = 0, pwmPin = 0;
  double rpm = 0;                    // positif = CW
  double countF = 0;                 // count kontinu
  uint32_t lastUs = 0;
  double kRpmPerPct = 44.0, tau = 0.25;
  int cpr = 800;
  double supplyV = 24.0;
  void update() {
    uint32_t now = micros();
    if (lastUs == 0) { lastUs = now; return; }
    double dt = (uint32_t)(now - lastUs) * 1e-6;
    lastUs = now;
    // pemetaan kebalikan dari mapDrive (diasumsikan sama dengan sketsa praktikum)
    double duty; int dirCW;
    if (dirPin) { dirCW = 1; duty = (255 - pwmPin) / 255.0; }
    else        { dirCW = 0; duty = pwmPin / 255.0; }
    double target = (dirCW ? 1.0 : -1.0) * kRpmPerPct * duty * 100.0;
    if (!dirPin && pwmPin == 0) target = 0;          // pola henti
    rpm += (target - rpm) * (dt / tau > 1 ? 1 : dt / tau);
    countF += rpm / 60.0 * cpr * dt;
  }
};
static SimMotor g_motor;

static inline void pinMode(int, int) {}
#define CHANGE 2
#define digitalPinToInterrupt(p) (p)
static inline void attachInterrupt(int, void (*)(), int) {}   // simulator tidak punya tepi PWM
static inline void digitalWrite(int pin, int v) { if (pin == 2) { g_motor.update(); g_motor.dirPin = v; } }
static inline void analogWrite(int pin, int v)  { if (pin == 3) { g_motor.update(); g_motor.pwmPin = v; } }
static inline void analogReadResolution(int) {}
static inline int analogRead(int pin) {
  g_motor.update();
  double mv = (pin == 10) ? g_motor.supplyV * 3.3 / 33.3 * 1000.0 : 1640.32 + 0.0;
  return (int)(mv / 3300.0 * 4095.0 + 0.5);
}

// ---- Encoder palsu ----
class Encoder {
  static constexpr int polarity =
#ifdef DRIVELAB_D2_FIXTURE
  -1;
#else
  1;
#endif
 public:
  Encoder(int, int) {}
  int32_t read() { g_motor.update(); return (int32_t)floor(g_motor.countF * polarity); }
};

// ---- Serial palsu ----
struct FakeSerial {
  void begin(long) { fcntl(0, F_SETFL, fcntl(0, F_GETFL) | O_NONBLOCK); }
  int available() { fill(); return n_ - i_; }
  int read() { fill(); return i_ < n_ ? buf_[i_++] : -1; }
  size_t write(const uint8_t* b, size_t n) {
    size_t off = 0;
    while (off < n) { ssize_t w = ::write(1, b + off, n - off); if (w > 0) off += w; else if (w < 0) usleep(100); }
    return n;
  }
 private:
  void fill() {
    if (i_ < n_) return;
    ssize_t r = ::read(0, buf_, sizeof buf_);
    if (r > 0) { n_ = r; i_ = 0; }
    else if (r == 0) { exit(0); }                    // PC menutup: simulator selesai
    else { n_ = i_ = 0; }
  }
  uint8_t buf_[256]; int n_ = 0, i_ = 0;
};
static FakeSerial Serial;

// ---- GPBR palsu ----
struct FakeGpbr { uint32_t SYS_GPBR[8] = {0}; };
static FakeGpbr g_gpbr;
#define GPBR (&g_gpbr)

#define ENCODER_OPTIMIZE_INTERRUPTS_FAKE
