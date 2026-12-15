# PENS DriveLab D2: ringkasan lengkap proyek (untuk review dan pembuatan ulang)

Dokumen ini merangkum seluruh proyek: tujuan, perangkat keras, firmware, protokol serial, aplikasi desktop, analisis, alat bantu, pengujian, status verifikasi, dan masalah yang diketahui. Isinya diambil dari kode sumber per 15-12-2026. Kalau dokumen ini berbeda dengan kode, yang benar adalah kode.

Penanda status yang dipakai di dokumen ini:
- **implemented**: kodenya ada.
- **tested**: lulus uji di PC.
- **verified**: sudah diamati berjalan di hardware lab.

---

## 1. Tujuan dan konteks

Kontrol kecepatan motor DC loop tertutup untuk tugas akhir praktikum Sistem Pengaturan Komputer (PENS). Sistem terdiri dari dua bagian:

- **Firmware** di Arduino Due: loop kontrol 50 Hz dengan mode OL/P/PI/PD/PID, supervisor keamanan (state machine dan fault), serta telemetri.
- **Aplikasi desktop Windows** (Python 3.12, PySide6 + pyqtgraph): koneksi serial, kontrol manual, plot live, rekam CSV, benchmark performa, dan auto-tune (identifikasi FOPDT + SIMC).

Komunikasi lewat **protokol serial v1** berbasis teks ASCII, 115200 baud, di Programming Port Due (COM10).

Aturan kerja proyek (dari CLAUDE.md):
- Bukti dulu sebelum mengubah apa pun.
- Perubahan kecil dan terarah.
- Jangan klaim hasil uji yang tidak dijalankan.
- Jangan menyarankan duty di atas 15% tanpa data arus motor.
- Tidak ada mode simulasi di aplikasi pengguna. Fixture hanya untuk uji software.

---

## 2. Perangkat keras

| Komponen | Detail |
|---|---|
| MCU | Arduino Due (SAM3X8E), Programming Port, COM10, 115200 baud. Membuka port membuat Due reset. |
| Driver motor | IBT-2 / BTS7960. DIR = D2, PWM = D3 (`analogWrite` 8 bit). |
| Pemetaan driver | CW: DIR=HIGH, PWM = 255 − duty. CCW: DIR=LOW, PWM = duty. Berhenti: DIR=LOW, PWM=0. |
| Encoder motor | D50/D52, library `Encoder` (`ENCODER_OPTIMIZE_INTERRUPTS`). CPR 800, ESIGN −1. |
| Sensor tegangan | A10, pembagi (30k+3,3k)/3,3k → VK = 10,0909. |
| Sensor arus | ACS712 di A11. IOFF 1640,32 mV, ISENS 122,1 mV/A (185 mV/A × 3,3/5). Belum dikalibrasi. |
| ADC | 12 bit, 8× oversampling, 3,3 V. |
| UI lokal | Rotary encoder D24/D25, tombol D26 (INPUT_PULLUP), LCD 16×2 pin (8,9,4,5,6,7), backlight D10 PWM 50. Keypad A0 diisolasi fisik dan tidak dipakai. |
| Catu | 24 V. |

Fakta terverifikasi: duty 15% ≈ 600 RPM (sekitar 40 RPM per %). Arus nominal motor belum diketahui, jadi batas duty dipertahankan di 15%.

---

## 3. Struktur repositori

```
pens_drivelab/
├─ firmware/
│  ├─ DriveLab/            sketsa aktif D2.0
│  │  ├─ DriveLab.ino      glue hardware: pin, ADC, encoder, tick, serial, UI lokal
│  │  ├─ drivelab_core.h   logika murni (state, kontrol, fault, perintah), bisa diuji di PC
│  │  └─ drivelab_proto.h  framing, parser, util angka, rpm10From, OutQueue
│  ├─ D1_probe/            firmware D1 lama sebagai pembanding
│  └─ tests/               host_test.cpp (uji core D1), run_tests.sh, sim/ (Arduino palsu + plant orde-1)
├─ app/
│  ├─ dashboard.py         GUI utama
│  ├─ protocol.py          encode/decode frame v1 (dipakai uji, fixture, dan kolom CSV)
│  ├─ analysis.py          segmentasi, fit FOPDT, SIMC, metrik, prediksi
│  ├─ make_fixture.py      generator fixture sintetis untuk uji parser
│  └─ test_protocol.py     unittest protokol
├─ tools/
│  ├─ drivelab_probe.py    Link serial (dipakai GUI) + CLI: log / static / shell
│  ├─ timeline.py          unwrap seq 16 bit / t_us 32 bit, deteksi sesi baru
│  └─ log_stats.py         statistik CSV (V, I, RPM, perkiraan CPR dan tanda encoder)
├─ tests/                  core.cpp, fixes.cpp, test_analysis.py, end_to_end.py, serial_gui.py, bench_table.py, data/
├─ runs/                   hasil eksperimen (CSV + JSON + metrics.json)
├─ Mulai.cmd               peluncur Windows (buat .venv, pip install, jalankan dashboard)
├─ requirements.txt        PySide6>=6.7,<7; pyqtgraph>=0.13.7,<0.15; pyserial==3.5; numpy>=1.26,<3; scipy>=1.12,<2
├─ README.md, CLAUDE.md
```

Build firmware memakai `arduino:sam@1.6.12`, Encoder@1.4.4, dan LiquidCrystal@1.0.7, dengan FQBN `arduino:sam:arduino_due_x_dbg`. Binary bawaan sengaja dihapus karena tidak bisa diverifikasi, jadi firmware harus dikompilasi sendiri.

---

## 4. Firmware D2.0

### 4.1 Penjadwalan (`DriveLab.ino`)
- `loop()` menjalankan `controlTick()` kalau `micros() >= nextTickUs` (Ts = 20 ms), lalu `pollSerial()` (maksimal 64 byte per iterasi), `sendOne()`, dan `localUI()`.
- Tick yang terlambat lebih dari 10 ms dihitung overrun (`ovr`). Keterlambatan maksimum disimpan di `tmaxUs`. Kalau ada tick yang terlewat, jadwal disinkronkan ulang.
- Count encoder dan waktu dibaca secara atomik. `dcnt = (cnt − lastCount) × ESIGN`. Kecepatan dihitung sebagai `rpm10 = dcnt·600000000 / (CPR·dt_us)`, dibulatkan, memakai Δt yang sebenarnya.
- Tegangan dan arus dihitung dari ADC. Lalu `core.tick(...)`, `driveWrite(dir,u10)`, dan frame F dikirim setiap tick.
- Frame S dikirim kalau `statusDirty` aktif, ditambah paksa sekali per detik.
- Pengiriman tidak memblok: satu frame per iterasi, dan hanya kalau UART diperkirakan sudah kosong (`n·90 µs + 200 µs`).
- `OutQueue` berisi 12 slot. Frame F dibuang kalau slot kosong tinggal 3 atau kurang, supaya ack dan event tetap muat. Frame F yang dibuang ditandai lewat bit DROP_PREV.
- `bootId` disimpan di register GPBR: bertahan saat reset, kembali ke 0 saat daya mati. Nilainya dikirim di frame I dan di `E,BOOT`.
- Saat boot: motor dalam keadaan aman lebih dulu, lalu frame I dan `E,BOOT` dikirim.

### 4.2 State machine (`drivelab_core.h`, kelas `Core`)
| Kode | State | Arti |
|---|---|---|
| 0 | IDLE | u = 0 |
| 1 | RUNNING | OL atau loop tertutup. Sub-fase `stopping` = ramp turun ke 0 lalu ke IDLE. |
| 2 | REVERSING | Ramp u ke 0, tunggu \|pv\| < 30 RPM selama 15 tick (300 ms), ganti arah, lanjut RUNNING. Timeout 5 s menjadi fault REV_TIMEOUT. |
| 3 | TUNING | Dipakai `TEST BEGIN ID` (harus mode OL). |
| 4 | FAULT | Fault terkunci. u ramp ke 0 dengan laju 350%/s. Perlu `CLEAR`. |

- Ramp start dan stop: 2,0%/tick (100%/s).
- Saat START, setpoint aktif (`activeSp`) juga dinaikkan bertahap dengan laju `SPR` RPM/s (default 1000).
- Selama `testing`, ramp start tidak dipakai: SP dan u langsung ke target.
- STOP/ABORT/TEST END/BYE memanggil `beginStop()`: mengakhiri tes, TUNING/REVERSING menjadi RUNNING dengan `stopping`, u diramp ke 0, lalu IDLE.

### 4.3 Hukum kontrol
- Error dinormalisasi ke satuan duty: `e = (activeSp − pv)/40`, dengan asumsi 40 RPM per %.
- `pv = rpm` sesuai arah terpilih (positif searah DIR).
- Turunan diambil dari PV (bukan error), difilter orde 1 dengan konstanta `tf` ms (default 60): `deriv += ((pv−lastPv)/(40·dt) − deriv)·dt/(tf+dt)`.
- Mode: 0 OL (u = `uCmd10`), 1 P, 2 PI, 3 PD, 4 PID. Bentuk paralel: `u = Kp·e + I − Kd·deriv`, dengan `I += Ki·e·dt`.
- Anti-windup (AW=1) dengan conditional integration: integral tidak bertambah kalau `proposed > limit` dan `delta > 0`, atau kalau `proposed < 0` dan `delta < 0`. Kondisi ini ditandai dengan flag `clamped`.
- Keluaran hanya satu arah dan dibatasi `[0, limit]`. `limit` = UMAX dalam ‰, default 150 (15%). Arah diatur oleh DIR, bukan oleh tanda u.
- Pindah mode tanpa lompatan: dari OL ke PI/PID saat RUNNING, integral diinisialisasi `u/10 − Kp·(sp−pv)/40`. Pindah ke OL mempertahankan u saat itu (`uCmd10 = u10`).
- Batas gain: Kp 0..10, Ki 0..100 (1/s), Kd 0..5 (s).

### 4.4 Fault (dicek setiap tick, kecuali sudah FAULT)
| Kode | Nama | Kondisi |
|---|---|---|
| 1 | COMM | Sesi remote dan tidak ada heartbeat selama lebih dari 1000 ms. `remote` menjadi false. |
| 2 | OVERSPEED | \|rpm\| > OVS (default 4025 = 1,15 × SP_MAX) |
| 3 | STALL | Driving, sudah ≥ 1,5 s sejak start, u ≥ min(30%, 80% × limit), \|pv\| < 20, selama 50 tick (1 s) |
| 4 | OVERCURRENT | ILIM > 0 dan \|I\| > ILIM selama 10 tick. Nonaktif secara default. |
| 5 | UNDERVOLT | Driving dan V < 18 V selama 10 tick |
| 6 | OVERVOLT | Driving dan V > 26 V selama 10 tick |
| 7 | ENC_SIGN | Driving, u > 0, pv < −50 RPM selama 10 tick (encoder terbalik) |
| 8 | REV_TIMEOUT | REVERSING lebih dari 5 s |
| 9 | OVERRUN | Tick terlambat 3 kali berturut-turut |

Syarat `CLEAR`: u = 0, \|rpm\| < 30, dan penyebab fault sudah tidak aktif (OVERSPEED, COMM tanpa sesi, V/I).

### 4.5 UI lokal (hanya di board)
- Rotary: kalau tidak remote dan tidak sedang tes, mengubah SP ±50 RPM per detent (mode tertutup) atau duty ±1% per detent (OL). Event `E,PARAM,L` dikirim.
- Tombol D26: menekan saat berjalan atau remote mengirim STOP. Menahan ≥ 800 ms saat IDLE dan tidak remote mengirim START.
- LCD bergantian setiap 3 s: (Mode, Output ‰) dan (SP, RPM).

---

## 5. Protokol serial v1

**Framing:** `$<payload>*HH\n`. HH adalah XOR semua byte payload dalam hex huruf besar. Panjang maksimum frame 120 byte. Field dipisah koma dan tidak boleh berisi `$ * ,`. Parser menyinkronkan ulang pada `$`. Perintah case-sensitive dan huruf besar.

### 5.1 MCU → PC
| Frame | Isi |
|---|---|
| **F** (50 Hz, 13 field) | `seq,t_us,st,md,dr,sp,rpm10,pv10,dcnt,u10,v_mV,i_mA,fl` |
| **S** (21 field) | `seq,uptime_ms,st,fault,md,dr,auth,kp,ki,kd,tf_ms,spr,aw,sp_max,rpm_ref,cpr,tmax_us,ovr,drop,rxerr,boot_id` |
| **I** | `PDL,1,D2.0,bootId,micros,cpr,SP_MAX(3500),RPM_REF(4000),Ts_ms(20)` |
| **A** | `id,OK|ERR,code[,detail]` |
| **E** | `seq,STATE,<n>` / `seq,FAULT,<nama>` / `seq,BOOT,<bootId>` / `seq,PARAM,L` |

Field F: `sp` adalah setpoint aktif (sudah diramp), `rpm10` adalah RPM×10 dengan positif = CW, `pv10` adalah RPM×10 searah arah terpilih, `u10` adalah duty dalam ‰, dan `dcnt` adalah delta count per tick.

Bit `fl`:

| Bit | Nama |
|---|---|
| b0 | SAT_HI (u ≥ limit) |
| b1 | SAT_LO (RUNNING dan u = 0) |
| b2 | CLAMPED (anti-windup aktif) |
| b3 | REMOTE |
| b4 | TESTING |
| b5 | STOPPING |
| b6–7 | PHASE tes (0..3) |
| b8 | SP_CHG (perintah SP/PWM/START/STOP berubah pada tick ini) |
| b9 | OVERRUN |
| b10 | DROP_PREV |

### 5.2 PC → MCU
- **H,n**: heartbeat 5 Hz, timeout 1000 ms.
- **C,id,VERB,args...**: perintah dengan id. Firmware menyimpan ack terakhir. Perintah dengan id yang sama dibalas dengan ack yang sama tanpa dieksekusi ulang (idempoten untuk retry), kecuali HELLO.

| Perintah | Argumen / batas | Catatan |
|---|---|---|
| HELLO v | v = 1 | Memulai sesi remote, membalas I + S |
| BYE | – | Mengakhiri remote dan STOP |
| GET PARAMS\|STATUS | – | Membalas S |
| STOP / ABORT | – | Selalu diterima |
| TEST BEGIN ID\|BENCH | IDLE. ID harus mode OL | testing = 1, phase = 1, state TUNING/RUNNING |
| TEST PHASE n | 0..3, hanya saat testing | |
| TEST END | – | beginStop |
| GAINS p i d | 0..10 / 0..100 / 0..5 | |
| MODE m | 0..4 | Tanpa lompatan (bumpless) |
| SP v | 0..3500 RPM | Menyalakan SP_CHG |
| TF ms | 20..500 | |
| SPR rpm/s | 1..20000 | |
| AW 0\|1 | | |
| START | Dari IDLE | Ramp start |
| DIR 0\|1 | Saat RUNNING menjadi REVERSING. Saat IDLE hanya kalau \|rpm\| < 30 | |
| PWM ‰ | 0..limit, hanya mode OL | |
| CLEAR | Lihat syarat di 4.4 | |
| CAL k v | Hanya saat IDLE: UMAX 0..1000 ‰, ILIM 0..50000 mA, CPR 100..20000, ESIGN ±1, VK 1..50, IOFF 0..3300 mV, ISENS 10..1000 mV/A, OVS 500..6000 RPM | Volatil (hilang saat reset) |

Aturan akses:
- HELLO, BYE, GET, STOP, dan ABORT selalu diterima.
- Perintah lain butuh sesi remote, kalau tidak dibalas LOCKED (6).
- Saat FAULT hanya CLEAR yang diterima, kalau tidak FAULT_ACTIVE (7).
- Saat testing hanya PWM, SP, TEST, dan STOP yang diterima.

Kode ack: 0 OK, 2 UNKNOWN_VERB, 3 BAD_ARG, 4 OUT_OF_RANGE, 5 WRONG_STATE, 6 LOCKED, 7 FAULT_ACTIVE, 8 NO_SESSION.

---

## 6. Sisi PC: Link serial (`tools/drivelab_probe.py`)

- `open_port(name)`: pyserial 115200 dengan timeout baca 0,05 s dan timeout tulis 1 s. Port `exec:<prog>` dipakai untuk simulator lewat stdin/stdout.
- `Link`:
  - Thread pembaca memisah baris dan memvalidasi XOR. Frame F masuk antrean `fq`, frame A masuk `acks` (dengan Condition), frame S masuk dict `status`, frame I masuk `ident`, frame E masuk `events`. `E,BOOT` menaikkan `epoch`.
  - Thread heartbeat mengirim H 5 Hz setelah connect.
  - `command(verb,*args, retries=3, timeout=0.25)` **memblok** sampai ack datang (maksimal sekitar 0,75 s), dengan id yang sama untuk setiap retry.
  - `connect()`: tunggu frame I (3 s), kirim HELLO 1, aktifkan heartbeat, lalu kirim CAL dari `calibration.json`.
- CLI:
  - `log`: rekam N detik ke CSV dan hitung frame yang hilang.
  - `static`: kurva statis OL, naik lalu turun per langkah duty, dengan rata-rata di akhir setiap tahan → `_summary.csv`.
  - `shell`: perintah interaktif.
- `Timeline`: unwrap seq dan t_us, menghitung frame yang hilang. Sesi baru terdeteksi saat epoch berubah, seq atau waktu tidak naik, atau loncatan besar.

---

## 7. Aplikasi desktop (`app/dashboard.py`)

Satu jendela `Dashboard(QWidget)` dengan tema gelap. `QTimer` 40 ms menjalankan `poll()`. **Semua perintah serial dijalankan di thread GUI.**

### 7.1 Header
- Combo port (hasil `comports()` ditambah COM10) dan tombol **Hubungkan / putus**.
- Baris status: `STATE · MODE · DIR · SP · fault`.

### 7.2 Panel kiri (kontrol manual)
- Angka RPM besar, ditambah `PWM % · V · mA`.
- Isian:
  - Mode (OL/P/PI/PD/PID)
  - Arah (Forward/CW, Reverse/CCW)
  - Setpoint 0..3500 RPM
  - PWM manual (%)
  - Batas duty (%), default 15
  - Kp, Ki, Kd
  - Filter D (ms)
  - Anti-windup ON/OFF
- **Terapkan kontrol** (`apply`):
  - Mengirim `CAL UMAX` (hanya saat IDLE), lalu GAINS, TF, AW, SP, MODE, DIR, dan PWM (kalau OL).
  - Ditolak kalau sedang ada eksperimen atau PWM melebihi batas.
- **START/STOP** (satu tombol, berganti warna):
  - START: harus IDLE dan \|rpm\| < 30, lalu `apply()` dan `START`.
  - STOP: mengirim STOP. Kalau ada eksperimen, eksperimen dibatalkan dan rekaman ditutup saat motor sudah IDLE dan u = 0.
- **Clear fault**: mengirim CLEAR.
- **Rekam CSV**: rekaman manual `runs/<stamp>_manual.csv` + `.json`. Tidak bisa dipakai selama eksperimen.

### 7.3 Tab Live
- Plot kecepatan (PV dan Setpoint) dan plot duty (%), dengan buffer 1500 sampel (30 s).

### 7.4 Tab Benchmark / Auto-Tune
Isian:
- Baseline ID tambahan (%), dipisah koma
- Benchmark baseline/step RPM (default 1000/2500)
- ID atau OL baseline/step % (default 5/15)
- Durasi tiap fase ID, default 6 s
- Auto-tune untuk PI/PID
- Preset Agresif/Seimbang/Konservatif (τc/θe = 1/2/4)
- Checkbox "Prediksi dengan kuantisasi PWM dan encoder"

Tombol:
- **Benchmark 3×** (`experiment("BENCH")`):
  - Syarat: IDLE dan tidak ada rekaman manual.
  - Mengirim `CAL UMAX`, `DIR 0` (benchmark selalu CW), MODE, TF, AW, GAINS.
  - Setiap ulangan: SP = base (dan PWM = ub kalau OL), buka rekaman, `TEST BEGIN BENCH`.
  - Fase 1 berjalan 6 s, lalu `TEST PHASE 2` + SP = step (atau PWM = us) selama 12 s, lalu `TEST END`, rekaman ditutup.
  - Metrik dihitung, kurva fase 2 ditumpuk di grafik, dan `*.metrics.json` disimpan.
  - Ulangan berikutnya dimulai setelah IDLE dan \|rpm\| < 30. Total 3 ulangan, lalu hasil rerata ± SD.
- **5 mode × 3** (`suite`): urutan 5 mode diacak, masing-masing menjalankan Benchmark 3× dengan gain yang sama dari panel.
- **Step ID + SIMC 3×** (`experiment("ID")`):
  - Mode OL, arah sesuai pilihan.
  - Setiap ulangan: fase 1 PWM = ub (hold), fase 2 PWM = us (hold), fase 3 kembali ke ub (hold).
  - Setelah 3 ulangan, `tune()` dijalankan. Kalau ada baseline tambahan, urutan diulang di titik-titik itu dengan amplitudo step yang sama.
  - Model yang dipilih adalah yang rerata RPM-nya paling dekat 2000 RPM.
  - Prediksi SIMC digambar dengan garis putus-putus. Usulan disimpan, dan teks berisi K, τ, θ, R², gain, prediksi OS, dan settling.
- **Terapkan usulan** (`accept`): harus IDLE dan sudah ada usulan, lalu dialog konfirmasi, lalu `GAINS` + `MODE` (2 = PI atau 4 = PID), dan isian panel diperbarui. Tidak menjalankan motor.

Tabel metrik (kolom Mode, Rise, OS, Settling, Error RPM, IAE, TV duty):
- Satu baris `<MODE> #n` setiap ulangan selesai.
- Satu baris `<MODE> rerata` (rerata ± SD) setelah 3 ulangan.
- Perubahan ini dibuat 14-12-2026 bersama uji regresi `tests/bench_table.py`.

Teks hasil: rerata ± SD semua metrik per mode.

### 7.5 `poll()` setiap 40 ms
- Telemetri dianggap putus kalau thread Link mati atau tidak ada frame lebih dari 2 s. Aplikasi lalu memutus koneksi dan memberi pesan.
- Untuk setiap frame F:
  - `Timeline.add`: kalau terdeteksi sesi baru (MCU reset), aplikasi memutus koneksi.
  - Frame ditulis ke CSV kalau sedang merekam.
  - `advance()` dijalankan kalau ada eksperimen. Exception apa pun membatalkan eksperimen (`ABORT`) dan pesannya ditampilkan di baris status.
- Plot dan label diperbarui.

Error ditampilkan di label bawah: setiap callback tombol dibungkus try/except.

### 7.6 Berkas keluaran (`runs/`)
- `<YYYYmmdd-HHMMSS-ffffff>_<manual|BENCH|ID>.csv`: 13 kolom F ditambah `session`.
- `.json` metadata: source (hardware/fixture), test_type, firmware (I), status (S), kalibrasi, parameter protokol eksperimen, session.
- `.metrics.json` untuk setiap ulangan BENCH.

### 7.7 Kalibrasi
`calibration.json` (opsional) di folder proyek, misalnya `{"CPR":800,"ESIGN":-1}`, dikirim sebagai CAL saat connect. Kalibrasi volatil: setiap kali port dibuka, Due reset ke nilai bawaan.

---

## 8. Analisis (`app/analysis.py`)

- `columns(rows)`: menolak rekaman yang lebih pendek dari 100 sampel, seq yang tidak berurutan, dt di luar 10..35 ms, atau rekaman yang berisi FAULT.
- `segments(rows, phase)`:
  - Mencari tepat satu sampel dengan PHASE = fase tersebut dan bit SP_CHG.
  - Baseline diambil 1 s sebelumnya (minimal 45 sampel). Data setelahnya minimal 140 sampel.
- `identify(rows, phase)`: fit FOPDT `y = y0 + K·Δu·(1−e^{−(t−θ)/τ})` dengan least_squares.
  - Satuan y = RPM/40, u dalam %.
  - Batas: τ 0,02..5 s, θ 0..0,5 s.
  - Ditolak kalau Δu < 1%, arah salah, respons terlalu kecil, R² < 0,95, atau durasi < 5τ.
- `tune(runs, pid, factor)`:
  - Perlu 3 ulangan. Setiap ulangan di-fit pada fase 2 (naik) dan fase 3 (turun).
  - Ditolak kalau CV τ ≥ 15%.
  - K, τ, θ dirata-rata. θe = θ + Ts/2 = θ + 0,01.
  - SIMC: `Kc = τ/(K(τc+θe))` dengan τc = factor·θe, dan `Ti = min(τ, 4(τc+θe))`.
  - PID: `Td = θe/3`, bentuk seri dikonversi ke paralel: `Kp = Kc(1+Td/Ti)`, `Ki = Kc/Ti`, `Kd = Kc·Td`.
  - Ditolak kalau gain melewati batas firmware.
- `metrics(rows, target, base)` (fase 2, perlu ≥ 8 s):
  - rise 10–90%.
  - OS% (hanya kalau melebihi 3σ ekor).
  - settling (pita max(2%·Δ, 3σ)).
  - error_rpm = target − yf, error_pct.
  - IAE dan ISE dari e = (target−y)/40 dalam jendela 0..8 s.
  - TV_pct = Σ\|Δu\|, RMS_du, sat_pct, energi (V·I).
  - yf adalah rerata 2 s terakhir.
- `predict(...)`: simulasi plant FOPDT linier dengan langkah 1 ms, kontrol diskret 20 ms yang meniru firmware (filter D, AW, saturasi), offset titik operasi, dan opsi kuantisasi PWM 8 bit dan encoder 3,75 RPM.

Referensi: Skogestad (2003). Grimholt & Skogestad (2013).

---

## 9. Pengujian

| Uji | Isi | Status di Windows (mesin user) |
|---|---|---|
| `app/test_protocol.py` | Frame emas, potongan chunk dan pemulihan, field tidak valid, fixture cocok dengan CSV | Lulus |
| `tests/test_analysis.py` | Clock/segmen, fit + metrik, menolak data datar | Lulus |
| `tests/core.cpp` (core D2) | Fault STALL, OVERCURRENT, UNDERVOLT, OVERVOLT, ENC_SIGN, REV_TIMEOUT, OVERRUN + clear; 5 mode, limit, reverse, stop, watchdog, tanda | Lulus |
| `tests/fixes.cpp` | STALL pada limit 15%, MODE→OL tanpa lompatan, PWM 151 ditolak | Lulus |
| `firmware/tests/host_test.cpp` | Uji core D1 (141 cek) | Lulus tanpa sanitizer. ASan/UBSan tidak tersedia di MinGW. |
| `tests/bench_table.py` | Replay 2 CSV benchmark asli: tabel terisi per ulangan + baris rerata | Lulus |
| `tests/end_to_end.py` | Sketsa dikompilasi dengan Arduino palsu (`sim/drive_main.cpp`) dan dijalankan lewat GUI asli: start/stop/CSV, ID → usulan → accept, BENCH → 3 metrics | **Tidak bisa jalan di Windows** (butuh `poll.h`/POSIX) |
| `tests/serial_gui.py` | pyserial lewat PTY → GUI: dua arah, STOP, CSV | **Tidak bisa jalan di Windows** (butuh `pty`) |

---

## 10. Status verifikasi di hardware

| Fitur | Status |
|---|---|
| Koneksi, telemetri F/S, OL CW/CCW, reversing | verified |
| Mode P dan PI (saturasi di 15%) | verified |
| Benchmark 3× mode P (target 200→500 RPM), tabel terisi | Teramati 14-12-2026 (respons sekitar 117 RPM, error sekitar 383 RPM, sesuai dugaan untuk P saja) |
| PI mengikuti setpoint yang bisa dicapai | belum |
| PID, PD | belum |
| Step ID + SIMC, Terapkan usulan | belum (ada CSV ID di `runs/` dari 11-12, hasil belum ditinjau) |
| 5 mode × 3 | belum |
| Watchdog cabut USB (COMM), STALL nyata | belum |
| Kalibrasi V/I, ILIM, arus nominal motor, duty > 15% | belum |

---

## 11. Masalah yang diketahui dan poin review

Setiap poin ditandai jenisnya: **[fakta]** atau **[tafsiran]**.

1. **[fakta] Perintah serial memblok thread GUI.** `Link.command` menunggu ack sampai 3 × 0,25 s per perintah. `apply()` mengirim 6–8 perintah berurutan dari thread GUI, sehingga UI bisa tampak "not responding" kalau ack lambat atau hilang. Perintah selama eksperimen (`advance` → `cmd`) juga dijalankan dari `poll()`. Kandidat perbaikan arsitektur: worker thread / antrean perintah.
2. **[fakta] Tidak ada pencegahan dua instance aplikasi.** Pada 14-12 dua jendela terbuka bersamaan. Instance lama memegang COM10 sehingga instance baru tidak menghasilkan rekaman.
3. **[fakta] Target benchmark default (1000→2500 RPM) tidak bisa dicapai pada limit 15% (≈ 600 RPM).** Benchmark OL 11-12 menghasilkan error ≈ 1900 RPM dan saturasi 100%. Default GUI atau validasi target perlu ditinjau.
4. **[fakta] Benchmark OL** memakai duty ub/us, tetapi metrik error dan IAE dihitung terhadap target RPM, sehingga hasilnya hanya bermakna kalau duty adalah invers kurva statis.
5. **[fakta] BENCH selalu memaksa DIR 0.** ID memakai arah pilihan.
6. **[fakta] Durasi fase BENCH di-hardcode** (6 s / 12 s). Durasi ID memakai isian "Durasi tiap fase".
7. **[fakta] Kalibrasi volatil.** Membuka port membuat Due reset, dan CAL dikirim ulang dari `calibration.json`.
8. **[fakta] Antrean event firmware (8)** membuang event kalau penuh.
9. **[fakta] `host_test.cpp` menguji core D1, bukan D2.** Core D2 diuji oleh `tests/core.cpp` dan `tests/fixes.cpp`.
10. **[fakta] Kemampuan uji di Windows terbatas.** Uji end-to-end dan sanitizer butuh Linux/WSL, yang belum terpasang.
11. **[fakta] Folder proyek belum berupa repositori git.**
12. **[tafsiran] Penormalan 40 RPM/% di firmware dan analisis** diambil dari satu titik (15% ≈ 600 RPM). Kalau kurva statis tidak linier atau ada deadband, skala error dan gain akan bergeser.

---

## 12. Jika aplikasi dibuat ulang: hal yang wajib dipertahankan

- Kompatibel dengan protokol v1 seperti di bagian 5. Perubahan protokol harus disebutkan secara eksplisit.
- Keselamatan:
  - Batas duty default 15%.
  - STOP selalu tersedia.
  - Heartbeat 5 Hz.
  - Ramp, AW, fault, dan CLEAR bersyarat tetap di firmware.
  - Aplikasi tidak melanjutkan eksperimen setelah MCU reset atau koneksi putus.
- Fitur GUI:
  - Kontrol manual.
  - Plot live PV/SP/duty.
  - Rekam CSV + JSON metadata.
  - Benchmark 3×, 5 mode × 3, Step ID + SIMC 3× (dengan baseline tambahan dan preset τc), prediksi (opsi kuantisasi), Terapkan usulan dengan konfirmasi.
  - Tabel metrik per ulangan dan rerata.
- Format berkas `runs/` (13 kolom F + session) agar data lama tetap bisa dibaca.
- Tidak ada mode simulasi di aplikasi pengguna. Fixture hanya untuk uji software.

## 13. Permintaan kepada reviewer

1. Tinjau desain firmware (state machine, kontrol, fault), protokol, dan aplikasi. Pisahkan **fakta** (kutip file dan baris) dari **tafsiran**.
2. Nilai poin di bagian 11. Mana yang bug, mana yang keputusan desain?
3. Usulkan arsitektur aplikasi baru, misalnya thread I/O terpisah dari GUI, tanpa mengubah perilaku yang sudah verified. Sebutkan setiap usulan yang mengubah protokol atau firmware.
4. Susun rencana uji: uji PC (termasuk cara menjalankan end-to-end di Windows) dan langkah uji lab dengan kriteria lulus yang jelas.
