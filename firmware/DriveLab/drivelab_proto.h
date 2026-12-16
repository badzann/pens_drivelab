// PENS DriveLab D1 - protokol serial v1 (bagian 6 spesifikasi v1.1).
// Header ini tidak bergantung pada Arduino, jadi diuji di PC (firmware/tests).
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

namespace dl {

constexpr uint8_t  PROTO_VERSION = 1;
constexpr size_t   MAX_FRAME     = 120;   // panjang maksimum frame, byte

// XOR semua byte antara '$' dan '*'.
inline uint8_t xorSum(const char* s, size_t n) {
  uint8_t c = 0;
  while (n--) c ^= (uint8_t)*s++;
  return c;
}

// Membungkus payload menjadi "$payload*HH\n". Mengembalikan panjang, 0 bila tidak muat
// atau melebihi MAX_FRAME.
inline size_t frameWrap(char* out, size_t cap, const char* payload) {
  size_t pl = strlen(payload);
  size_t total = 1 + pl + 3 + 1;
  if (total > MAX_FRAME || total + 1 > cap) return 0;
  out[0] = '$';
  memcpy(out + 1, payload, pl);
  snprintf(out + 1 + pl, 5, "*%02X", (unsigned)xorSum(payload, pl));
  out[1 + pl + 3] = '\n';
  out[1 + pl + 4] = 0;
  return total;
}

inline int hexVal(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

// Parser frame byte per byte. Membuang byte sampai '$', sinkron ulang pada '$' berikutnya.
class FrameParser {
 public:
  enum Result : uint8_t { NONE, OK, BAD };

  Result feed(uint8_t b) {
    if (b == '$') {
      Result r = (active_ && n_ > 0) ? BAD : NONE;   // frame sebelumnya terpotong
      active_ = true;
      n_ = 0;
      return r;
    }
    if (!active_) return NONE;
    if (b == '\r') return NONE;
    if (b == '\n') {
      active_ = false;
      return finish();
    }
    if (n_ >= MAX_FRAME - 2) {      // isi frame melebihi batas (total > MAX_FRAME)
      active_ = false;
      return BAD;
    }
    buf_[n_++] = (char)b;
    return NONE;
  }

  // Valid hanya tepat setelah feed() mengembalikan OK. Berisi payload tanpa '$', '*HH'.
  char* payload() { return buf_; }

 private:
  Result finish() {
    // minimal: 1 byte payload + "*HH"
    if (n_ < 4 || buf_[n_ - 3] != '*') return BAD;
    int h = hexVal(buf_[n_ - 2]), l = hexVal(buf_[n_ - 1]);
    if (h < 0 || l < 0) return BAD;
    size_t pl = n_ - 3;
    if (xorSum(buf_, pl) != (uint8_t)((h << 4) | l)) return BAD;
    buf_[pl] = 0;
    return OK;
  }

  char    buf_[MAX_FRAME + 1];
  uint8_t n_ = 0;
  bool    active_ = false;
};

// Memecah string di tempat pada koma. Mengembalikan jumlah field.
inline int splitFields(char* s, char** f, int maxf) {
  int n = 0;
  if (maxf <= 0) return 0;
  f[n++] = s;
  for (; *s; ++s) {
    if (*s == ',') {
      *s = 0;
      if (n >= maxf) return n;   // field berlebih diabaikan
      f[n++] = s + 1;
    }
  }
  return n;
}

// Parser angka ketat: seluruh string harus berupa angka.
inline bool parseInt(const char* s, long& out) {
  if (!s || !*s) return false;
  const char* p = s;
  if (*p == '+' || *p == '-') ++p;
  if (!*p) return false;
  for (const char* q = p; *q; ++q) if (*q < '0' || *q > '9') return false;
  if (p - s + strlen(p) > 10) return false;
  out = strtol(s, nullptr, 10);
  return true;
}

inline bool parseFloat(const char* s, float& out) {
  if (!s || !*s) return false;
  bool digit = false;
  for (const char* q = s; *q; ++q) {
    if (*q >= '0' && *q <= '9') digit = true;
    else if (*q != '+' && *q != '-' && *q != '.') return false;
  }
  if (!digit) return false;
  char* end = nullptr;
  double v = strtod(s, &end);
  if (!end || *end) return false;
  out = (float)v;
  return true;
}

// RPM x10 dari delta count. rpm = dcnt*60e6 / (cpr*dt_us). Pembulatan ke terdekat.
inline int32_t rpm10From(int32_t dcnt, int32_t cpr, uint32_t dt_us) {
  if (dt_us == 0 || cpr <= 0) return 0;
  int64_t num = (int64_t)dcnt * 600000000LL;
  int64_t den = (int64_t)cpr * (int64_t)dt_us;
  int64_t half = den / 2;
  return (int32_t)((num >= 0 ? num + half : num - half) / den);
}

// Pengukur PWM dari tepi pin (D2.1). edge() dipanggil dari ISR CHANGE, take() sekali per
// jendela kirim dengan interrupt mati. Satu siklus = naik -> turun -> naik.
struct PwmMeter {
  static constexpr uint32_t kMaxPeriodUs = 20000;   // jeda lebih lama = PWM diam, bukan periode
  uint32_t rise = 0, high = 0, sumPeriod = 0, sumHigh = 0;
  uint16_t n = 0;
  bool haveRise = false, haveHigh = false;

  void edge(uint32_t t, bool level) {
    if (level) {
      uint32_t period = t - rise;
      if (haveRise && haveHigh && period <= kMaxPeriodUs && n < 60000) {
        sumPeriod += period; sumHigh += high; ++n;
      }
      rise = t; haveRise = true; haveHigh = false;
    } else if (haveRise) {
      high = t - rise; haveHigh = true;
    }
  }
  // Rata-rata siklus sejak take() terakhir, dibulatkan. n = 0 berarti tidak ada siklus utuh.
  void take(uint16_t& count, uint32_t& periodUs, uint32_t& highUs) {
    count = n;
    periodUs = n ? (sumPeriod + n / 2) / n : 0;
    highUs = n ? (sumHigh + n / 2) / n : 0;
    sumPeriod = sumHigh = 0; n = 0;
  }
};

// Debounce input digital (D2.1). Level baru diterima setelah stabil holdMs, sehingga
// lonjakan derau motor pada pull-up lemah tidak terbaca sebagai tekanan tombol.
struct Debounce {
  uint32_t since = 0;
  bool raw = false, stable = false;
  bool update(bool level, uint32_t nowMs, uint32_t holdMs = 30) {
    if (level != raw) { raw = level; since = nowMs; }
    else if (raw != stable && nowMs - since >= holdMs) stable = raw;
    return stable;
  }
};

// Antrean frame keluar. Frame F dibuang bila ruang sisa kurang dari kHeadroom
// supaya ack dan event tetap muat.
class OutQueue {
 public:
  static constexpr uint8_t kSlots    = 12;
  static constexpr uint8_t kHeadroom = 3;

  struct Slot { char b[MAX_FRAME + 1]; uint8_t n; };

  bool pushFrame(const char* payload, bool isFast) {
    uint8_t freeSlots = kSlots - count_;
    if (freeSlots == 0 || (isFast && freeSlots <= kHeadroom)) { ++dropped_; return false; }
    Slot& s = q_[(head_ + count_) % kSlots];
    size_t n = frameWrap(s.b, sizeof s.b, payload);
    if (n == 0) { ++dropped_; return false; }
    s.n = (uint8_t)n;
    ++count_;
    return true;
  }
  bool empty() const { return count_ == 0; }
  const Slot& front() const { return q_[head_]; }
  void pop() { head_ = (head_ + 1) % kSlots; --count_; }
  uint32_t dropped() const { return dropped_; }

 private:
  Slot     q_[kSlots];
  uint8_t  head_ = 0, count_ = 0;
  uint32_t dropped_ = 0;
};

}  // namespace dl
