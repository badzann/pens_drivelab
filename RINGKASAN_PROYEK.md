# PENS DriveLab D2 — ringkasan proyek dan bukti uji

Dokumen ini merangkum seluruh proyek: tujuan, perangkat keras, firmware, protokol serial, aplikasi desktop, analisis, alat bantu, pengujian, status verifikasi, dan masalah yang diketahui. Isinya diambil dari kode sumber per 15-12-2026 (`31e34ed`, isi sama dengan `b260514`). Rebuild desktop B1–B4 dan perbaikan B5–B8 sudah diterapkan. Firmware D2.0 dan protokol v1 tetap dibekukan. Kalau dokumen ini berbeda dengan kode, yang benar adalah kode.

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
| Pemetaan driver | Untuk d = pembulatan u10 × 255/1000, CW memakai DIR HIGH dan PWM 255 − d, CCW memakai DIR LOW dan PWM d. Jika d = 0, DIR LOW dan PWM 0 (`drivelab_core.h:63–69`). |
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
pens-drivelab/
├─ firmware/
│  ├─ DriveLab/            sketsa aktif D2.0
│  │  ├─ DriveLab.ino      glue hardware: pin, ADC, encoder, tick, serial, UI lokal
│  │  ├─ drivelab_core.h   logika murni (state, kontrol, fault, perintah), bisa diuji di PC
│  │  └─ drivelab_proto.h  framing, parser, util angka, rpm10From, OutQueue
│  ├─ D1_probe/            firmware D1 lama sebagai pembanding
│  └─ tests/               host_test.cpp (uji core D1), run_tests.sh, sim/ (Arduino palsu + plant orde-1)
├─ app/
│  ├─ dashboard.py         GUI, validasi, antrean telemetri, tabel dan plot
│  ├─ serial_worker.py     SerialWorker, pembatalan dan prioritas STOP
│  ├─ experiment.py        Experiment dan Recorder
│  ├─ style.py, icons/     tema Qt dan ikon SVG
│  ├─ protocol.py          encode/decode frame v1 (dipakai uji, fixture, dan kolom CSV)
│  ├─ analysis.py          segmentasi, fit FOPDT, SIMC, metrik, prediksi
│  ├─ make_fixture.py      generator fixture sintetis untuk uji parser
│  └─ test_protocol.py     unittest protokol
├─ tools/
│  ├─ drivelab_probe.py    Link serial (dipakai GUI) + CLI: log / static / shell
│  ├─ timeline.py          unwrap seq 16 bit / t_us 32 bit, deteksi sesi baru
│  └─ log_stats.py         statistik CSV (V, I, RPM, perkiraan CPR dan tanda encoder)
├─ tests/
│  ├─ core.cpp, fixes.cpp                  regresi D2
│  ├─ fake_port.py, test_worker.py         serial palsu dan worker
│  ├─ test_gui.py, test_analysis.py        dashboard dan analisis
│  ├─ bench_table.py, data/, id_sequence.py replay CSV BENCH dan ID
│  └─ end_to_end.py, serial_gui.py         integrasi POSIX
├─ runs/                   hasil eksperimen (CSV + JSON + metrics.json)
├─ Mulai.cmd               peluncur Windows (buat .venv, pip install, jalankan dashboard)
├─ requirements.txt        PySide6>=6.7,<7; pyqtgraph>=0.13.7,<0.15; pyserial==3.5; numpy>=1.26,<3; scipy>=1.12,<2
└─ README.md, CLAUDE.md, RINGKASAN_PROYEK.md
```

Build firmware memakai `arduino:sam@1.6.12`, Encoder@1.4.4, dan LiquidCrystal@1.0.7, dengan FQBN `arduino:sam:arduino_due_x_dbg`. Binary bawaan sengaja dihapus karena tidak bisa diverifikasi, jadi firmware harus dikompilasi sendiri.

---

## 4. Firmware D2.0

D2.1 (16-12-2026, izin Haekal) sama dengan D2.0, dengan dua tambahan. Pertama, `CAL UMAX` juga diterima saat RUNNING, dan batas yang turun langsung memotong duty. Kedua, D2.1 mengukur PWM pin D3: interrupt CHANGE pada pin yang sama (register PIO tetap terbaca saat pin dipegang timer TIOA7), `PwmMeter` di `drivelab_proto.h` merata-rata siklus utuh, lalu frame **W** dikirim tiap 100 ms. Ketiga, tombol lokal D26 di-debounce 30 ms dan STOP dari tombol itu dilaporkan sebagai `E,STOP,L`. Dashboard menampilkannya dan menyimpannya di `events` JSON rekaman.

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
| **I** | `PDL,1,D2.1,bootId,micros,cpr,SP_MAX(3500),RPM_REF(4000),Ts_ms(20)` |
| **A** | `id,OK|ERR,code[,detail]` |
| **E** | `seq,STATE,<n>` / `seq,FAULT,<nama>` / `seq,BOOT,<bootId>` / `seq,PARAM,L` / `seq,STOP,L` (D2.1: STOP dari tombol lokal D26) |
| **W** (D2.1) | `n,period_us,high_us,level,pwm`: rata-rata n siklus utuh dalam 100 ms, level pin saat ini, nilai `analogWrite` terakhir. n = 0 berarti pin diam. Tidak direkam ke CSV. |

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
| CAL k v | Hanya saat IDLE, kecuali UMAX yang juga diterima saat RUNNING (D2.1): UMAX 0..1000 ‰, ILIM 0..50000 mA, CPR 100..20000, ESIGN ±1, VK 1..50, IOFF 0..3300 mV, ISENS 10..1000 mV/A, OVS 500..6000 RPM | Volatil (hilang saat reset) |

Aturan akses:
- HELLO, BYE, GET, STOP, dan ABORT selalu diterima.
- Perintah lain butuh sesi remote, kalau tidak dibalas LOCKED (6).
- Saat FAULT hanya CLEAR yang diterima, kalau tidak FAULT_ACTIVE (7).
- Saat testing hanya PWM, SP, TEST, dan STOP yang diterima.

Kode ack: 0 OK, 2 UNKNOWN_VERB, 3 BAD_ARG, 4 OUT_OF_RANGE, 5 WRONG_STATE, 6 LOCKED, 7 FAULT_ACTIVE, 8 NO_SESSION.

---

## 6. Komunikasi serial dan worker

### Link dan sesi

- `tools/drivelab_probe.py:115–228` membuka port pada 115200 baud (timeout baca 50 ms, tulis 1 s). Thread pembaca memvalidasi XOR, mengantrekan F di `fq`, memisahkan ACK (A), status (S), identitas (I) dan event (E). BOOT menaikkan nomor sesi internal `epoch`.
- `tools/drivelab_probe.py:229–283` mengirim H tiap 0,2 s setelah HELLO berhasil. Heartbeat dan perintah berbagi kunci saat menulis satu frame. `Link.command` melepas kunci sebelum menunggu ACK lewat `Condition`. Maksimal tiga percobaan dengan ID yang sama dan waktu tunggu 250 ms per percobaan. Penulisan yang macet bisa menambah waktu dan menunda H.
- Sebelum menulis, termasuk saat mencoba ulang, Link memeriksa pembatalan dan `epoch`. ACK yang sudah masuk mendapat prioritas jika sesinya masih sama. ACK lama tidak mengesahkan perintah di sesi baru.
- `tools/timeline.py` menangani rollover `seq` 16 bit dan `t_us` 32 bit, menghitung sampel yang hilang dan mendeteksi pergantian sesi.

### Jalur perintah dashboard

`app/serial_worker.py:26–184` menjalankan koneksi dan batch perintah pada thread terpisah. GUI menerima sinyal Qt `linkUp`, `linkDown` dan `done(tag, ok, pesan, kegagalan)`. Kegagalan membawa jenis dan nama perintah jika tersedia. STOP, ABORT dan penutupan koneksi diprioritaskan, membangunkan penunggu ACK dan membatalkan antrean biasa. START yang masih mengantre tidak dijalankan setelah STOP. Perintah yang sudah terkirim tetap perlu dihentikan di firmware.

Saat tersambung, Link menunggu I hingga 3 detik, mengirim HELLO 1, mengaktifkan H dan mengirim CAL dari `calibration.json` bila tersedia. Worker meminta status dan memeriksa identitas D2.0/D2.1 serta protokol. Dashboard mengosongkan antrean F awal dan memulai Timeline baru (`app/dashboard.py:507–529`). Kalibrasi bersifat volatil.

CLI menyediakan `shell`, `log` dan `static` (kurva naik/turun dan `_summary.csv`). Tutup koneksi GUI sebelum memakai port yang sama. `exec:` hanya untuk fixture pengujian.

---

## 7. Aplikasi desktop

### 7.1 Jendela, kontrol manual dan grafik

- `app/dashboard.py:975–993` memakai `QLockFile` pada `pens_drivelab.lock` di direktori sementara Qt. Saat berganti versi, tutup dashboard lama lalu buka `Mulai.cmd` lagi.
- `app/dashboard.py:174–254` menampilkan status dan pembacaan RPM bertanda, duty, V serta mA. Blok kiri berisi Gerak, Batas dan Kontroler. Isian bisa digulir. Pilihan port, **Hubungkan/Putuskan**, **START/STOP**, **Terapkan kontrol**, **Clear fault** dan **Rekam CSV** tetap di luar area gulir.
- Nilai awal formulir meliputi SP 450 RPM, PWM OL 10%, batas 15%, Kp 0,5, Ki dan Kd nol, filter D 60 ms dan anti-windup ON. Saat terhubung, mode, arah, gain, filter dan AW mengikuti status S. Isian yang tidak berlaku untuk mode aktif dinonaktifkan.
- `app/dashboard.py:570–669` memeriksa IDLE dan |RPM| < 30 untuk START. **Terapkan kontrol** selalu mengirim CAL UMAX lebih dulu (saat RUNNING butuh D2.1; kenaikan di atas batas terkonfirmasi memakai dialog non-modal), lalu GAINS, TF, AW, SP, MODE, DIR dan PWM untuk OL. START mengirim pengaturan dulu. STOP membatalkan eksperimen. Rekaman manual tetap berjalan hingga **Selesai merekam**, putus, gagal atau aplikasi ditutup.
- `app/dashboard.py:277–382, 400–408` menampilkan tab **Live** (PV/SP dan duty efektif `u10/10`) dan **Eksperimen**. Ikon hapus muncul saat kursor di atas grafik, di kiri bawah dekat **A**. Di Live kedua grafik berbagi riwayat sehingga keduanya kosong bersama. Di Eksperimen hanya kurva dan legenda yang dibersihkan. Tabel, hasil teks dan CSV tetap ada.

### 7.2 Telemetri dan penghentian

`poll()` berjalan tiap 40 ms. Dashboard mengolah antrean F 50 Hz untuk CSV dan eksperimen, menyimpan 1500 sampel grafik (sekitar 30 detik) dan memperbarui tampilan. Jika Link mati, F berhenti lebih dari 2 s atau Timeline mendeteksi sesi baru, koneksi dihentikan, pekerjaan dibatalkan dan pengguna perlu menghubungkan ulang. Tidak ada pelanjutan otomatis.

Setelah STOP, dashboard menunggu ACK dan F yang diterima sesudahnya dengan duty nol dan status IDLE atau FAULT untuk melepas status tunggu. Penutupan normal rekaman eksperimen dengan `user_stop` mensyaratkan IDLE. Frame IDLE lama di antrean tidak cukup. Tunggu poros berhenti secara fisik (`app/dashboard.py:876–956`).

### 7.3 Benchmark dan Step ID

Syarat awal berupa IDLE, |RPM| < 30, tanpa rekaman manual dan tanpa operasi motor tertunda. Validasi ada di `app/dashboard.py:718–780`.

- **Benchmark 3×** menjalankan mode pilihan tiga kali dalam arah CW (DIR 0). Baseline 6 s dan step 12 s. Bawaan 200 → 450 RPM untuk loop tertutup dan 5 → 15% untuk OL.
- **3A** membatasi step RPM untuk Benchmark loop tertutup dan paket lima mode. Perkiraan maksimum = 40 × batas duty dalam persen. Di atas 90% maksimum muncul peringatan dan di atas maksimum permintaan ditolak. Pada batas 15%, 540 RPM lolos, 541–600 mendapat peringatan, 601 ke atas ditolak. OL tunggal dan ID memakai validasi duty. Semua jalur memeriksa step RPM > baseline.
- **5 mode × 3** mengacak urutan blok lima mode dengan tiga ulangan per blok. Satu set gain berlaku untuk seluruh paket. Peringatan Ki nol (PI/PID) dan Kd nol (PD/PID) bisa muncul bersama peringatan RPM, termasuk jika OL mendapat giliran pertama. Peringatan tidak membatalkan pengujian.
- **4A** menampilkan Mode, Rise, OS, Settling, RPM akhir, Error (RPM), IAE dan TV duty. OL menampilkan **—** untuk tiga kolom terakhir. `N/A` menandai nilai yang tidak berhingga atau tidak terdefinisi. RPM akhir = step − error_rpm. Tabel menambah baris per ulangan dan rerata ± simpangan baku sampel setelah tiga ulangan. Berkas `.metrics.json` menyertakan `mode` dan tetap menyimpan kunci lama (`app/dashboard.py:830–851` dan `app/experiment.py:215–224`).
- **Step ID + SIMC 3×** memakai OL sesuai arah pilihan. Tiap ulangan menjalankan baseline → step → baseline, bawaan 5 → 15 → 5% dengan tiap fase 6 s (rentang 3–60 s). Baseline tambahan dipisah koma. Amplitudo step dipertahankan dan semua titik harus memenuhi batas duty.
- Setelah tiga ulangan per titik dan hasil fit valid, aplikasi memilih model dengan rerata RPM baseline terdekat ke 2000 RPM. Ini acuan pemilihan model. Preset Agresif/Seimbang/Konservatif memakai τc/θe = 1/2/4. Prediksi PI/PID dapat menyertakan kuantisasi PWM dan encoder. **Terapkan usulan** meminta konfirmasi saat IDLE, lalu mengirim GAINS dan MODE. START terpisah (`app/experiment.py:231–259` dan `app/dashboard.py:853–875`).

### 7.4 Urutan eksperimen

`app/experiment.py:127–224` menunggu konfirmasi setup dan baseline (SP, ditambah PWM untuk OL/ID) sebelum membuka berkas dan mengirim TEST BEGIN. Peralihan fase mengirim TEST PHASE disertai SP atau PWM. Penanda perubahan (bit 256) yang tiba sebelum ACK disimpan. Transisi menunggu ACK dan durasi fase.

Batas tunggu fase atau penanda 2 s diperiksa saat F diproses menggunakan jam monoton PC atau selisih waktu MCU. Fase tak terduga, FAULT, hilangnya sampel atau interval di luar 10–35 ms membatalkan eksperimen. Aplikasi meminta ABORT saat masih terhubung. Pada akhir normal, CSV berhenti di batas sampel. Hasil baru diproses setelah ACK TEST END. Ulangan berikutnya menunggu IDLE dan |RPM| < 30.

### 7.5 Berkas keluaran

`runs/<YYYYmmdd-HHMMSS-ffffff>_<manual|BENCH|ID>.csv` menyimpan `seq,t_us,st,md,dr,sp,rpm10,pv10,dcnt,u10,v_mV,i_mA,fl,session`. Metadata `.json` berisi `source`, `started_at`, `test_type`, `firmware`, `status`, `calibration`, `protocol` dan `session`. Status S adalah salinan saat membuka berkas. Periksa mode eksperimen pada `protocol` dan kolom `md` di F karena status S bisa tertinggal.

`Recorder` memakai file sementara dan `os.replace` untuk memperbarui metadata sekali per rekaman (`app/experiment.py:31–100`). Hasil analisis BENCH tersimpan terpisah di `.metrics.json`.

Di rekaman baru, dashboard menambahkan objek `"end"` ke `.json` setelah CSV ditutup. Isinya `reason`, `message` (bisa kosong), dan `ended_at` (waktu lokal PC, `YYYYmmdd-HHMMSS-ffffff`).

| `reason` | Artinya |
|---|---|
| `completed` | Firmware mengonfirmasi `TEST END` untuk satu ulangan. Analisis masih bisa menolak datanya. |
| `user_stop` | Operator menekan STOP saat eksperimen. Aplikasi menunggu konfirmasi STOP dan telemetri baru IDLE dengan duty nol. |
| `abort` | Aplikasi membatalkan rekaman, misalnya karena fase hilang, fault atau gagal menulis CSV. Lihat `message`. |
| `disconnected` | Koneksi diputus, telemetri terputus atau MCU memulai sesi baru. |
| `manual_stop` | Operator memilih **Selesai merekam** pada rekaman manual. |
| `app_closed` | Jendela ditutup ketika rekaman masih aktif. |

`"end"` bisa tidak ada pada data lama, rekaman aktif, aplikasi yang berhenti mendadak atau kegagalan penyimpanan. Jangan menyimpulkan penyebabnya dari ketiadaan kunci ini.

---

## 8. Analisis (`app/analysis.py`)

- `columns(rows)`: menolak rekaman yang lebih pendek dari 100 sampel, seq yang tidak berurutan, dt di luar 10..35 ms, atau rekaman yang berisi FAULT.
- `segments(rows, phase)`:
  - Mencari tepat satu sampel dengan PHASE = fase tersebut dan bit SP_CHG.
  - Baseline diambil 1 s sebelumnya (minimal 45 sampel). Data setelahnya minimal 140 sampel.
- `identify(rows, phase)`: fit FOPDT `y = y0 + K·Δu·(1−e^{−(t−θ)/τ})` dengan least_squares.
  - Satuan y = RPM/40, u dalam %.
  - Batas: τ 0,02..5 s, θ 0..0,5 s.
  - Ditolak kalau |Δu| < 1%, arah salah, respons terlalu kecil, R² < 0,95, atau durasi < 5τ.
- `tune(runs, pid, factor)`:
  - Perlu 3 ulangan. Setiap ulangan di-fit pada fase 2 (naik) dan fase 3 (turun).
  - Ditolak kalau CV sampel τ ≥ 15% pada salah satu arah.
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

Perintah lengkap ada di [README](README.md#uji-pc-di-windows). Berikut cakupan uji PC pada kode B8. Hasil ini terpisah dari pengujian motor.

| Berkas | Cakupan | Hasil Windows |
|---|---|---|
| `app/test_protocol.py` | Frame, checksum, pemulihan dan fixture | 4 lulus |
| `tests/test_worker.py` | Port palsu, ACK, heartbeat, pembatalan, prioritas STOP dan sesi | 12 lulus |
| `tests/test_gui.py` | Kontrol, grafik, lock terisolasi, fase, kehilangan F, kesalahan I/O, metadata akhir | 42 lulus |
| `tests/test_analysis.py` | Segmen, fit, metrik dan penolakan data datar | 3 lulus |
| `tests/bench_table.py` | Replay dua CSV OL, baris per ulangan dan rerata, tanda — dan RPM akhir | Lulus |
| `tests/id_sequence.py` | Replay dua CSV ID dari `runs/`, urutan perintah dan pemisahan rekaman | Lulus |
| `tests/core.cpp` dan `tests/fixes.cpp` | Core D2, fault, reversing, STOP, STALL pada batas 15%, transisi OL dan penolakan PWM di atas limit | Keduanya lulus |

`firmware/tests/host_test.cpp` menguji D1. Sanitizer di `firmware/tests/run_tests.sh` dan integrasi `tests/end_to_end.py` (ID dan BENCH) serta `tests/serial_gui.py` (PTY) memakai Linux/WSL. Belum dijalankan dalam verifikasi B9.

---

## 10. Status verifikasi di hardware

### Fakta dari lab

- Sesi awal membuktikan koneksi, telemetri, OL CW/CCW, reversing, P, PI dengan saturasi dan tabel Benchmark P 200 → 500 RPM.
- **H1, 15 Desember 2026 pukul 09.59.35–10.03.53** — 15 hasil BENCH berurutan di `runs/` mendukung keberhasilan **5 mode × 3** (OL, PI, PID, P, PD). Gain yang tercatat Kp 0,5, Ki = Kd = 0. Sesi ini menguji urutan mode. Efek I dan D tidak bisa dibandingkan dari data ini.
- **C1, 15 Desember 2026 pukul 11.31–11.36**, versi B6 `e3c1268`, batas 15%. Ringkasan berikut mengacu pada `runs/20261215-113110-293142_manual.csv` dan berkas BENCH/ID sesi tersebut.

| Uji C1 | Hasil dari rekaman |
|---|---|
| Koneksi dan rekaman manual | 4059 frame dalam sekitar 81 s, interval 20 ms tanpa celah seq. CSV dan JSON tersimpan. |
| OL, STOP dan arah | Pada 10% sekitar 375–384 RPM. Empat STOP mencapai IDLE dan duty nol dalam 0,08–0,10 s. Poros masih meluncur 26–68 RPM saat IDLE. REVERSING sekitar 0,38 s. |
| PI 450 RPM | Kp 0,5 dan Ki 1. Keadaan stabil 448,6 ± 14,6 RPM, sampel 420–480 RPM. Duty sekitar 11,7%, maksimum 12,1%. |
| Benchmark PI 200 → 450 | Tiga hasil. Rise 1,55–1,70 s, OS 0%, settling 2,6–3,0 s, error 0,1–0,3 RPM, IAE sekitar 6,4 dan saturasi 0%. |
| Step ID | Tiga ulangan lengkap. Evaluasi terpisah atas enam fit memberi R² naik 0,915–0,920 dan turun 0,680–0,686. τ mencapai batas bawah 0,020 s. Semua ditolak dan tidak ada usulan SIMC. |

### Tafsiran dan keputusan

Run OL 09.59.35 memberi rise 10–90% sekitar 38 ms pada 5 → 15%. Dengan asumsi respons orde satu, τ ≈ 38/2,2 ≈ 17 ms. Ini perkiraan kasar yang lebih pendek dari Ts 20 ms. Data mendukung dugaan bahwa respons terlalu cepat untuk model dan sampling saat ini. Penyebab pastinya belum terbukti.

Haekal menetapkan **tuning manual berbasis Benchmark**. Step ID dan SIMC tetap tersedia. Batas bawah τ 20 ms dan ambang R² 0,95 tetap berlaku (`app/analysis.py:37–78`).

### Yang belum terbukti dan kriteria uji berikutnya

- Penolakan step 700 RPM baru dilaporkan secara lisan. Pada batas 15% dan mode PI, simpan bukti pesan penolakan. Lulus bila motor tetap IDLE dan tidak ada rekaman baru.
- STOP di tengah Benchmark belum terbukti di lab. Lulus bila tidak ada ulangan lanjutan, duty turun ke nol, status IDLE, poros berhenti dan JSON baru mencatat `user_stop`.
- Uji gangguan USB hanya dalam kondisi lab yang disetujui pendamping. Periksa penghentian motor, fault COMM saat watchdog berlaku, penutupan rekaman dengan `disconnected` dan tidak ada START otomatis setelah tersambung ulang.
- Peringatan gain nol B7 dan metadata B8 belum diuji di hardware. Periksa bahwa peringatan muncul sesuai mode dan satu ulangan lengkap mencatat `completed`. Bukti C1 berasal dari versi sebelum kedua perubahan itu.
- Efek Kd nonnol pada PD/PID, penerapan usulan SIMC nyata, STALL fisik, kalibrasi V/I, ILIM dan arus nominal belum terverifikasi. Pertahankan batas 15%.

---

## 11. Hasil review dan batasan

Kode C1–C5 di tabel adalah nomor temuan review. Sesi lab C1 di bagian 10 memiliki penomoran terpisah.

| Temuan | Hasil perbaikan dan bukti PC |
|---|---|
| R1, C5 | Setup dan baseline harus dikonfirmasi sebelum membuka CSV dan mengirim BEGIN. Callback yang dibatalkan tidak memulai ulangan. Lihat `app/experiment.py:127–139` dan `tests/test_gui.py:294`. |
| R2, C1, C4 | STOP memutus tunggu ACK dan mencegah retry serta START yang masih mengantre. Heartbeat diuji saat ACK hilang (`tests/test_worker.py:82–137`). |
| R3, C3 | Batas waktu fase dan penanda, deteksi gap, reset dan putus. Eksperimen tidak dilanjutkan otomatis (`tests/test_gui.py`). |
| R4, R5 | Kegagalan berkas tidak menghalangi penghentian. STOP berulang menunggu IDLE baru dan tidak menutup rekaman manual (`tests/test_gui.py:376–494`). |
| C2 | Uji kunci memakai lokasi sementara sendiri (`tests/test_gui.py:621–622`). |
| K1–K3 | ACK sesi sama yang sudah tiba dipakai, jenis kegagalan dikirim terpisah dan penutupan ganda tidak mengulang linkDown (`tests/test_worker.py:138–172`). |
| K4 | Fase 0 sesudah fase aktif dilaporkan sebagai penghentian oleh firmware (`tests/test_gui.py:354`). |
| C6, C7, C8 | B8 mencatat akhir rekaman baru. B9 memperbarui dokumentasi. Penolakan fit dipertahankan sesuai keputusan tuning manual. |

**Batasan yang masih relevan**

- `status` di JSON bisa tertinggal walau setup sudah dikonfirmasi. Bandingkan dengan `protocol` dan telemetri aktif. Penyebab berakhirnya run 09.59.08 belum diketahui.
- Tooltip duty di `app/dashboard.py:61–62` menyamakan duty dengan waktu D3 bernilai tinggi. Pada CW dan duty nonnol berlaku pembalikan di `firmware/DriveLab/drivelab_core.h:63–69`. Grafik menampilkan perintah efektif motor.
- K5 masih berupa catatan review. `Recorder.close` memiliki nilai bawaan `manual_stop`. Saat memeriksa pemanggil baru, pastikan alasan yang dikirim sesuai jalur penghentian.
- Skala 40 RPM/% hanya perkiraan dari titik 15% sekitar 600 RPM. Deadband dan beban dapat memengaruhi hasil. Kalibrasi hilang saat reset. Antrean event firmware dapat membuang event saat penuh.

---

## 12. Perilaku yang wajib dipertahankan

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
3. Periksa jalur STOP, pembatalan perintah dan kompatibilitas data lama. Minta persetujuan sebelum mengubah arsitektur, protokol atau firmware.
4. Susun rencana uji: uji PC (termasuk cara menjalankan end-to-end di Windows) dan langkah uji lab dengan kriteria lulus yang jelas.
