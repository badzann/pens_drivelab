// Uji logika D1 di PC (tanpa Arduino). Bangun dan jalankan: lihat run_tests.sh
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../D1_probe/drivelab_core.h"

using namespace dl;

static int g_checks = 0;
#define CHECK(c) do { ++g_checks; if (!(c)) { printf("GAGAL %s:%d  %s\n", __FILE__, __LINE__, #c); exit(1); } } while (0)

// ---- helper: kirim satu perintah teks ke core ----
static Ack cmd(Core& c, uint32_t nowMs, const char* line) {
  char buf[128];
  strncpy(buf, line, sizeof buf - 1); buf[sizeof buf - 1] = 0;
  char* f[10];
  int n = splitFields(buf, f, 10);
  return c.onCommand(nowMs, f[0], f + 1, n - 1);
}

// ---- motor orde-1 sederhana: rpm -> count ----
struct Plant {
  double rpm = 0, gain = 44.0, tau = 0.25;   // 44 RPM per % duty, K dan tau hanya untuk uji
  void step(double u_pct, double dt) { rpm += (gain * u_pct - rpm) * dt / tau; }
};

static void test_checksum_examples() {
  // contoh frame di spesifikasi bagian 6
  struct { const char* payload; const char* hh; } ex[] = {
    {"F,1042,20840312,1,4,0,2000,19875,19875,1325,448,24010,512,0", "58"},
    {"C,17,SP,2000", "68"},
    {"H,42", "62"},
    {"A,17,OK,0", "5F"},
    {"C,18,GAINS,1.2000,0.0800,0.0200", "23"},
  };
  for (auto& e : ex) {
    char out[MAX_FRAME + 2];
    size_t n = frameWrap(out, sizeof out, e.payload);
    CHECK(n > 0);
    char want[160];
    snprintf(want, sizeof want, "$%s*%s\n", e.payload, e.hh);
    CHECK(strcmp(out, want) == 0);
  }
  // contoh F berukuran 64 byte di spesifikasi
  char out[MAX_FRAME + 2];
  CHECK(frameWrap(out, sizeof out, "F,1042,20840312,1,4,0,2000,19875,19875,1325,448,24010,512,0") == 64);
}

static void feedStr(FrameParser& p, const char* s, FrameParser::Result* last, int* okCount, int* badCount, char* payloadOut) {
  for (; *s; ++s) {
    FrameParser::Result r = p.feed((uint8_t)*s);
    if (r == FrameParser::OK) { ++*okCount; strcpy(payloadOut, p.payload()); }
    if (r == FrameParser::BAD) ++*badCount;
    *last = r;
  }
}

static void test_parser() {
  FrameParser p; FrameParser::Result last = FrameParser::NONE; int ok = 0, bad = 0; char pl[128] = "";
  feedStr(p, "$C,17,SP,2000*68\n", &last, &ok, &bad, pl);
  CHECK(ok == 1 && bad == 0 && !strcmp(pl, "C,17,SP,2000"));
  feedStr(p, "$C,17,SP,2000*68\r\n", &last, &ok, &bad, pl);       // CRLF diterima
  CHECK(ok == 2);
  feedStr(p, "$C,17,SP,2000*69\n", &last, &ok, &bad, pl);         // checksum salah
  CHECK(ok == 2 && bad == 1);
  feedStr(p, "sampah$H,42*62\n", &last, &ok, &bad, pl);           // byte sebelum '$' dibuang
  CHECK(ok == 3 && !strcmp(pl, "H,42"));
  feedStr(p, "$C,17,SP,20$H,42*62\n", &last, &ok, &bad, pl);      // frame terpotong, sinkron ulang di '$'
  CHECK(ok == 4 && bad == 2);
  feedStr(p, "$H,42*6x\n", &last, &ok, &bad, pl);                 // hex tidak valid
  CHECK(bad == 3);
  feedStr(p, "$*00\n", &last, &ok, &bad, pl);                     // payload kosong
  CHECK(bad == 4);
  feedStr(p, "$H,42*6a\n", &last, &ok, &bad, pl);                 // hex huruf kecil: 62 ok? 6a != 62 -> salah
  CHECK(bad == 5);
  char longf[300]; memset(longf, 'A', sizeof longf); longf[0] = '$'; longf[299] = 0;
  feedStr(p, longf, &last, &ok, &bad, pl);
  feedStr(p, "\n", &last, &ok, &bad, pl);
  CHECK(bad >= 6);
  feedStr(p, "$H,42*62\n", &last, &ok, &bad, pl);                 // pulih setelah frame panjang
  CHECK(!strcmp(pl, "H,42"));
}

static void test_parser_fuzz() {
  // Aliran campuran: byte acak, frame valid, frame rusak. Frame valid harus lolos tepat
  // satu kali walau di antara derau, dan tidak ada frame rusak yang lolos.
  FrameParser p; unsigned long sent = 0, got = 0, falseOk = 0;
  srand(12345);
  for (long i = 0; i < 400000; ++i) {
    int kind = rand() % 4;
    char fr[MAX_FRAME + 2]; size_t n = 0;
    if (kind == 0) {                       // derau
      int len = rand() % 40;
      for (int k = 0; k < len; ++k) { uint8_t b = (uint8_t)(rand() & 0xFF); if (b == '$') b = '#'; p.feed(b); }
      continue;
    }
    char pl[64]; snprintf(pl, sizeof pl, "C,%d,PWM,%d", rand() % 1000, rand() % 1001);
    n = frameWrap(fr, sizeof fr, pl);
    if (kind == 2) fr[1 + rand() % (int)(n - 5)] ^= 0x01;     // rusakkan satu bit di isi (bukan di '$')
    if (kind == 3 && n > 6) n -= 1 + rand() % 4;               // frame terpotong
    bool valid = (kind == 1);
    if (valid) ++sent;
    for (size_t k = 0; k < n; ++k) {
      FrameParser::Result r = p.feed((uint8_t)fr[k]);
      if (r == FrameParser::OK) { if (valid) ++got; else ++falseOk; }
    }
    if (kind == 3) p.feed('\n');          // mengakhiri frame terpotong
  }
  CHECK(got == sent);
  CHECK(falseOk == 0);
  printf("  fuzz: %lu frame valid lolos dari %lu, %lu frame rusak lolos\n", got, sent, falseOk);
}

static void test_numbers() {
  long v; float f;
  CHECK(parseInt("123", v) && v == 123);
  CHECK(parseInt("-5", v) && v == -5);
  CHECK(!parseInt("", v) && !parseInt("12a", v) && !parseInt("1.5", v) && !parseInt("+", v) && !parseInt("99999999999", v));
  CHECK(parseFloat("1.2000", f) && f > 1.19f && f < 1.21f);
  CHECK(!parseFloat("nan", f) && !parseFloat("inf", f) && !parseFloat("0x10", f) && !parseFloat("1e3", f) && !parseFloat(".", f));
  // RPM: 800 count/rev, 20 ms. 1 count -> 3.75 RPM (spesifikasi bagian 3)
  CHECK(rpm10From(1, 800, 20000) == 38);       // 37.5 -> 38
  CHECK(rpm10From(-1, 800, 20000) == -38);
  CHECK(rpm10From(0, 800, 20000) == 0);
  CHECK(rpm10From(1, 800, 0) == 0);
  CHECK(rpm10From(1000, 800, 20000) == 37500);  // 3750 RPM
  int32_t r = rpm10From(2000, 800, 20000);      // 7500 RPM, tidak overflow 32-bit
  CHECK(r == 75000);
}

static void test_mapdrive() {
  DriveOut o;
  o = mapDrive(0, 0);    CHECK(o.dirHigh == 0 && o.pwm == 0);       // henti
  o = mapDrive(1, 0);    CHECK(o.dirHigh == 0 && o.pwm == 0);
  o = mapDrive(0, 1000); CHECK(o.dirHigh == 1 && o.pwm == 0);       // CW penuh: PWM = 255 - 255
  o = mapDrive(0, 500);  CHECK(o.dirHigh == 1 && o.pwm == 255 - 128);
  o = mapDrive(1, 1000); CHECK(o.dirHigh == 0 && o.pwm == 255);     // CCW penuh
  o = mapDrive(1, 500);  CHECK(o.dirHigh == 0 && o.pwm == 128);
  o = mapDrive(1, 1);    CHECK(o.pwm == 0);                          // di bawah 1 langkah PWM
  o = mapDrive(1, 2000); CHECK(o.pwm == 255);                        // di-clamp
  o = mapDrive(0, -5);   CHECK(o.dirHigh == 0 && o.pwm == 0);
}

static void test_queue() {
  OutQueue q;
  for (int i = 0; i < 9; ++i) CHECK(q.pushFrame("F,1", true));       // 12 slot, sisa 3 untuk non-F
  CHECK(!q.pushFrame("F,1", true) && q.dropped() == 1);              // F dibuang saat tinggal headroom
  CHECK(q.pushFrame("A,1,OK,0", false));
  CHECK(q.pushFrame("A,2,OK,0", false));
  CHECK(q.pushFrame("A,3,OK,0", false));
  CHECK(!q.pushFrame("A,4,OK,0", false) && q.dropped() == 2);       // penuh
  CHECK(!q.empty() && !strncmp(q.front().b, "$F,1*", 5) && q.front().n == 8);   // "$F,1*HH\n"
  int n = 0; while (!q.empty()) { q.pop(); ++n; }
  CHECK(n == 12);
  CHECK(q.pushFrame("F,1", true));
}

// ---- skenario sesi ----
struct Rig {
  Core c; Plant pl; uint32_t ms = 1000; uint32_t tickN = 0; bool hb = true; double maxRpm = 0;
  // satu tick 20 ms; heartbeat dikirim tiap 200 ms bila hb
  void tick() {
    ms += 20; ++tickN;
    if (hb && tickN % 10 == 0) c.onHeartbeat(ms);
    double u = c.u10 / 10.0;
    pl.step(u, 0.02);
    if (pl.rpm > maxRpm) maxRpm = pl.rpm;
    int32_t rpm10 = (int32_t)(pl.rpm * 10.0 + (pl.rpm >= 0 ? 0.5 : -0.5));
    c.tick(ms, rpm10);
  }
  void run(int n) { while (n--) tick(); }
  Ack C(const char* s) { return cmd(c, ms, s); }
};

static void test_locked_before_hello() {
  Rig r;
  CHECK(r.C("START").code == ACK_LOCKED);
  CHECK(r.C("PWM,300").code == ACK_LOCKED);
  CHECK(r.C("DIR,1").code == ACK_LOCKED);
  CHECK(r.C("CLEAR").code == ACK_LOCKED);
  CHECK(r.C("CAL,CPR,800").code == ACK_LOCKED);
  CHECK(r.C("GET,STATUS").code == ACK_OK && r.C("GET,STATUS").sendS);
  CHECK(r.C("STOP").code == ACK_OK);                 // STOP selalu diterima
  CHECK(r.C("FOO").code == ACK_UNKNOWN_VERB);
  CHECK(r.C("SP,2000").code == ACK_UNKNOWN_VERB && !strcmp(r.C("SP,2000").detail, "NOT_IN_D1"));
  CHECK(r.C("HELLO").code == ACK_BAD_ARG);
  CHECK(r.C("HELLO,2").code == ACK_OUT_OF_RANGE);
  Ack a = r.C("HELLO,1");
  CHECK(a.code == ACK_OK && a.sendI && r.c.remote);
}

static void test_run_stop() {
  Rig r;
  r.C("HELLO,1");
  CHECK(r.C("PWM,500").code == ACK_OK);
  CHECK(r.c.u10 == 0);                               // PWM saja tidak menggerakkan motor
  CHECK(r.C("START").code == ACK_OK && r.c.st == ST_RUNNING);
  r.tick();
  CHECK(r.c.spChgOut);                               // SP_CHG pada tick penerapan
  CHECK(r.c.u10 == 20);                              // ramp 100 %/s = 2% per tick
  r.tick();
  CHECK(!r.c.spChgOut && r.c.u10 == 40);
  r.run(24);
  CHECK(r.c.u10 == 500);                             // ramp selesai tepat di target (25 tick)
  // perubahan u berikutnya langsung berlaku (mode OL, tanpa slew)
  r.C("PWM,800"); r.tick();
  CHECK(r.c.u10 == 800 && r.c.spChgOut);
  r.C("PWM,0"); r.tick();
  CHECK(r.c.u10 == 0 && r.c.st == ST_RUNNING);
  r.C("PWM,600"); r.tick();
  CHECK(r.c.u10 == 600);
  // STOP: ramp turun, flag STOPPING, lalu IDLE
  r.C("STOP"); r.tick();
  CHECK(r.c.stopping && r.c.u10 == 580 && r.c.st == ST_RUNNING);
  CHECK(r.C("START").code == ACK_WRONG_STATE);       // tidak bisa START saat berhenti
  int ticks = 1;
  while (r.c.st == ST_RUNNING && ticks < 100) { r.tick(); ++ticks; }
  CHECK(r.c.st == ST_IDLE && r.c.u10 == 0 && !r.c.stopping);
  CHECK(ticks == 30);                                // 600 -> 0 dengan 20/tick
  CHECK(r.C("STOP").code == ACK_OK);                 // idempoten
  CHECK(r.C("START").code == ACK_OK);                // dan bisa jalan lagi
}

static void test_dir_rules() {
  Rig r;
  r.C("HELLO,1");
  CHECK(r.C("DIR,2").code == ACK_OUT_OF_RANGE);
  CHECK(r.C("DIR,x").code == ACK_BAD_ARG);
  CHECK(r.C("DIR,1").code == ACK_OK && r.c.dir == 1);
  r.C("PWM,300"); r.C("START"); r.run(3);
  CHECK(r.C("DIR,1").code == ACK_OK);                // nilai sama: idempoten
  CHECK(r.C("DIR,0").code == ACK_WRONG_STATE);       // berbalik saat berjalan ditolak di D1
  CHECK(r.c.dir == 1);
  CHECK(r.C("PWM,1001").code == ACK_OUT_OF_RANGE);
  CHECK(r.C("PWM,-1").code == ACK_OUT_OF_RANGE);
  CHECK(r.C("PWM,abc").code == ACK_BAD_ARG);
  CHECK(r.C("PWM").code == ACK_BAD_ARG);
  CHECK(r.c.u10 > 0);                                // perintah salah tidak mengubah output
}

static void test_comm_fault() {
  Rig r;
  r.C("HELLO,1"); r.C("CAL,OVS,6000"); r.C("PWM,1000"); r.C("START");   // 100% di plant uji = 4400 RPM, di atas batas awal 4025
  r.run(80);                                         // 1,6 s, heartbeat jalan
  CHECK(r.c.st == ST_RUNNING && r.c.u10 == 1000 && r.c.remote);
  r.hb = false;                                      // PC berhenti mengirim heartbeat
  uint32_t lost = r.ms;
  int t = 0;
  while (r.c.st != ST_FAULT && t < 200) { r.tick(); ++t; }
  CHECK(r.c.st == ST_FAULT && r.c.fault == FLT_COMM);
  uint32_t detect = r.ms - lost;
  CHECK(detect > 1000 && detect <= 1000 + 200 + 20);  // heartbeat terakhir sampai deteksi: timeout 1 s
  CHECK(!r.c.remote);                                // sesi berakhir
  // ramp turun cepat: u dari 1000 ke 0 dalam <= 300 ms
  int t2 = 0;
  while (r.c.u10 > 0 && t2 < 100) { r.tick(); ++t2; }
  CHECK(r.c.u10 == 0);
  CHECK(t2 * 20 <= 300 + 20);
  printf("  COMM: deteksi %u ms setelah heartbeat terakhir yang diterima, ramp ke 0 dalam %d ms\n", (unsigned)detect, t2 * 20);
  // pulih: tanpa sesi, CLEAR ditolak. HELLO lalu CLEAR diterima setelah motor berhenti
  CHECK(r.C("CLEAR").code == ACK_LOCKED);
  CHECK(r.C("START").code == ACK_LOCKED);
  r.hb = true;
  CHECK(r.C("HELLO,1").code == ACK_OK);              // HELLO diterima dalam FAULT
  CHECK(r.C("START").code == ACK_FAULT_ACTIVE);
  CHECK(r.C("PWM,100").code == ACK_FAULT_ACTIVE);
  r.run(20);                                         // motor melambat sesuai plant (tau 0,25 s)
  // masih berputar? plant 44 RPM/%: setelah ramp 0 ... tunggu sampai < 30 RPM
  int w = 0; while (r.pl.rpm >= 30.0 && w++ < 400) r.tick();
  CHECK(r.pl.rpm < 30.0);
  CHECK(r.C("CLEAR").code == ACK_OK && r.c.st == ST_IDLE && r.c.fault == FLT_NONE);
}

static void test_comm_fault_idle() {
  Rig r;
  r.C("HELLO,1"); r.run(5);
  r.hb = false; r.run(80);                           // sesi REMOTE tanpa heartbeat, motor IDLE
  CHECK(r.c.st == ST_FAULT && r.c.fault == FLT_COMM);
}

static void test_no_heartbeat_requirement_without_session() {
  Rig r; r.hb = false;
  r.run(300);                                        // LOCAL: tidak ada watchdog
  CHECK(r.c.st == ST_IDLE && r.c.fault == FLT_NONE);
  r.c.onHeartbeat(r.ms);                             // heartbeat tanpa sesi diabaikan
  CHECK(!r.c.remote);
}

static void test_overspeed() {
  Rig r;
  r.C("HELLO,1"); r.C("PWM,1000"); r.C("START");
  r.pl.gain = 60.0;                                  // 6000 RPM pada 100%, melebihi 4025
  int t = 0;
  while (r.c.st != ST_FAULT && t < 600) { r.tick(); ++t; }
  CHECK(r.c.st == ST_FAULT && r.c.fault == FLT_OVERSPEED);
  CHECK(r.maxRpm < 4025 + 200);                      // fault terpicu di sekitar batas
  Event e; bool sawFault = false;
  while (r.c.popEvent(e)) if (e.kind == EV_FAULT && e.arg == FLT_OVERSPEED) sawFault = true;
  CHECK(sawFault);
  printf("  OVERSPEED: fault pada %.0f RPM (batas 4025), puncak %.0f RPM\n", r.pl.rpm, r.maxRpm);
  CHECK(r.C("CLEAR").code == ACK_WRONG_STATE);       // motor masih berputar
  int w = 0; while (r.pl.rpm >= 30.0 && w++ < 600) r.tick();
  CHECK(r.C("CLEAR").code == ACK_OK && r.c.st == ST_IDLE);
}

static void test_overspeed_threshold_cal() {
  Rig r;
  r.C("HELLO,1");
  CHECK(r.C("CAL,OVS,499").code == ACK_OUT_OF_RANGE);
  CHECK(r.C("CAL,OVS,6001").code == ACK_OUT_OF_RANGE);
  CHECK(r.C("CAL,OVS,5000").code == ACK_OK && r.c.cal.ovsRpm == 5000);
  r.C("PWM,1000"); r.C("START");
  r.pl.gain = 46.0;                                  // 4600 RPM: di atas 4025 tetapi di bawah 5000
  r.run(300);
  CHECK(r.c.st == ST_RUNNING && r.pl.rpm > 4500);
  CHECK(r.C("CAL,CPR,900").code == ACK_WRONG_STATE); // CAL hanya saat IDLE
}

static void test_cal() {
  Rig r;
  r.C("HELLO,1");
  CHECK(r.C("CAL,CPR").code == ACK_BAD_ARG);
  CHECK(r.C("CAL,CPR,50").code == ACK_OUT_OF_RANGE);
  CHECK(r.C("CAL,CPR,816").code == ACK_OK && r.c.cal.cpr == 816);
  CHECK(r.C("CAL,ESIGN,-1").code == ACK_OK && r.c.cal.esign == -1);
  CHECK(r.C("CAL,ESIGN,0").code == ACK_OUT_OF_RANGE);
  CHECK(r.C("CAL,VK,10.09").code == ACK_OK && r.c.cal.vk > 10.08f && r.c.cal.vk < 10.10f);
  CHECK(r.C("CAL,VK,nan").code == ACK_BAD_ARG);
  CHECK(r.C("CAL,IOFF,1650").code == ACK_OK && r.c.cal.ioffMv == 1650.0f);
  CHECK(r.C("CAL,IOFF,4000").code == ACK_OUT_OF_RANGE);
  CHECK(r.C("CAL,ISENS,122.1").code == ACK_OK);
  CHECK(r.C("CAL,XYZ,1").code == ACK_BAD_ARG);
}

static void test_bye_stops() {
  Rig r;
  r.C("HELLO,1"); r.C("PWM,400"); r.C("START"); r.run(30);
  CHECK(r.c.u10 == 400);
  CHECK(r.C("BYE").code == ACK_OK && !r.c.remote);
  r.run(40);
  CHECK(r.c.st == ST_IDLE && r.c.u10 == 0);
  CHECK(r.C("START").code == ACK_LOCKED);
}

static void test_state_events() {
  Rig r; Event e;
  r.C("HELLO,1"); r.C("PWM,100"); r.C("START"); r.run(10); r.C("STOP"); r.run(10);
  int states[8], n = 0;
  while (r.c.popEvent(e)) if (e.kind == EV_STATE && n < 8) states[n++] = e.arg;
  CHECK(n == 2 && states[0] == ST_RUNNING && states[1] == ST_IDLE);
}

int main() {
  struct { const char* name; void (*fn)(); } tests[] = {
    {"checksum_examples", test_checksum_examples},
    {"parser", test_parser},
    {"parser_fuzz", test_parser_fuzz},
    {"numbers", test_numbers},
    {"mapdrive", test_mapdrive},
    {"queue", test_queue},
    {"locked_before_hello", test_locked_before_hello},
    {"run_stop", test_run_stop},
    {"dir_rules", test_dir_rules},
    {"comm_fault", test_comm_fault},
    {"comm_fault_idle", test_comm_fault_idle},
    {"no_session_no_watchdog", test_no_heartbeat_requirement_without_session},
    {"overspeed", test_overspeed},
    {"overspeed_cal", test_overspeed_threshold_cal},
    {"cal", test_cal},
    {"bye_stops", test_bye_stops},
    {"state_events", test_state_events},
  };
  for (auto& t : tests) { printf("[ RUN ] %s\n", t.name); t.fn(); printf("[ OK  ] %s\n", t.name); }
  printf("\nSemua uji lulus (%d pemeriksaan).\n", g_checks);
  return 0;
}
