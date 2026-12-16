# PENS DriveLab D2

Aplikasi Windows untuk mengendalikan motor DC dengan Arduino Due, memantau kecepatan dan membandingkan respons kontroler. Gunakan firmware D2.1 (D2.0 masih diterima, tetapi batas duty hanya bisa diubah saat IDLE), protokol v1 pada 115200 baud dan **batas duty 15%** untuk semua mode. Arus nominal motor belum diketahui.

## Membuka aplikasi

1. Siapkan Python 3.12 di PATH. Klik dua kali **Mulai.cmd** di folder proyek. Peluncur membuat `.venv` dan memasang dependensi saat pertama dijalankan. Siapkan sebelum ke lab bila internet terbatas.
2. Hanya satu jendela dashboard yang bisa berjalan. Untuk memakai kode baru, hentikan motor, selesaikan rekaman, putuskan koneksi, tutup jendela lama, lalu buka **Mulai.cmd** lagi.
3. Bila D2.1 sudah terpasang, lanjutkan ke kontrol manual. Untuk pemasangan pertama, ikuti bagian firmware di bawah.

Dari PowerShell di folder proyek, jalankan `.\Mulai.cmd`. Setelah instalasi, perintah langsungnya `.\.venv\Scripts\python.exe app\dashboard.py`.

## Memutar rekaman tanpa Arduino

Saat status **OFFLINE**, buka folder `runs/` di File Explorer. Seret **satu file CSV** ke jendela DriveLab dan lepaskan. Tab **Replay** baru muncul setelah CSV berhasil dibaca dan rekaman langsung berjalan. Seret CSV lain untuk mengganti rekaman di tab yang sama.

- **Jeda**, **Putar**, **Dari awal**, penggeser waktu dan pilihan 0,25× hingga 4× mengatur pemutaran. Pindah tab menjeda rekaman. Menghubungkan Arduino menutup Replay. Saat terhubung, aplikasi mengabaikan drop CSV.
- Grafik atas memperlihatkan PV dan setpoint. Angka Poros bertanda negatif saat berputar mundur. Grafik bawah dapat menampilkan duty, tegangan atau arus. Kedua grafik bisa digeser dan dizoom. Klik ganda mengembalikan seluruh rentang waktu.
- Rekaman memakai waktu MCU relatif terhadap sampel pertama. Jika nomor sampel melompat, kurva terputus dan angka dikosongkan selama jeda. Gunakan CSV DriveLab satu sesi, 13 kolom F dengan atau tanpa kolom `session`. Gelombang pin PWM tidak tersimpan dalam CSV.
- Replay hanya membaca data, tanpa mengirim perintah ke motor. Status di dalam tab berasal dari rekaman. Kontrol motor di kiri tetap terpisah.

## Kontrol manual dan rekam CSV

1. Periksa rangkaian dan batas catu bersama pendamping lab. Tutup Serial Monitor atau probe yang memakai port yang sama. Di blok kiri pilih Programming Port (contoh COM10), klik **Hubungkan**. Daftar port diperbarui otomatis setiap detik saat belum terhubung. Port Arduino ditaruh paling atas, dan port yang baru dicolok langsung terpilih. Tunggu status IDLE, telemetri bergerak dan poros berhenti. Tombol kini bertuliskan **Putuskan**.
2. Pilih OL, arah yang sesuai, PWM manual 10% dan batas 15%. **START** mengirim pengaturan lalu menjalankan motor. Tombol berubah menjadi **STOP** dan tetap terlihat saat isian digulir. **Terapkan kontrol** mengirim batas duty lebih dulu, lalu perubahan parameter. Dengan D2.1, batas bisa diubah saat motor berjalan. Kenaikan di atas batas yang sudah dikonfirmasi memunculkan dialog yang tidak mengunci tombol STOP.
3. Di **Live**, bandingkan kecepatan terukur (PV) dengan target (SP). Grafik Duty menunjukkan perintah efektif motor. Saat CW dan duty nonnol, level pin D3 terbalik terhadap duty efektif. Arahkan kursor ke grafik **PWM** untuk melihat frekuensi, periode, waktu high, duty pin dan duty ke motor dari pengukuran D2.1.
   - Tarik dengan tombol kiri untuk menggeser. Gulir di grafik untuk memperbesar atau memperkecil waktu di posisi kursor. Gulir pada sumbu kiri untuk mengatur skala nilai. Pada PWM, skala LOW/HIGH tetap. Grafik kecepatan dan duty selalu menampilkan rentang waktu yang sama. Petunjuk ini muncul saat kursor diam di sumbu.
   - Klik dua kali di area grafik untuk kembali ke tampilan otomatis. Telemetri dan rekaman tetap berjalan selama grafik digeser. Grafik kecepatan dan duty kembali otomatis bila rentang yang dilihat sudah lewat dari riwayat 30 detik, atau bila hasil zoom-out melewati waktu sekarang dan data baru sudah mencapai tepi kanan.
   - Ikon hapus di samping **A** mengosongkan grafik kecepatan dan duty bersama. Di **Eksperimen**, cara geser dan zoom sama. Ikon hapus hanya membersihkan kurva dan legenda. Tabel, berkas dan rekaman tetap ada.
4. Klik **Rekam CSV** untuk merekam manual. Tekan **STOP**, pastikan IDLE, duty 0% dan tunggu poros benar-benar berhenti. STOP tidak mengakhiri rekaman manual. Klik **Selesai merekam** agar bagian saat motor berhenti ikut tersimpan.
5. Untuk uji PI pada rig ini, contoh yang sudah diuji adalah 450 RPM, Kp 0,5 dan Ki 1. Ulangi START dan STOP. Saat selesai klik **Putuskan**. Jika muncul “MCU memulai sesi baru (reset)”, periksa kondisi motor dan kabel, hubungkan lagi dan tunggu telemetri baru. Eksperimen lama tidak dilanjutkan otomatis. Jika ada fault, selesaikan penyebabnya sebelum **Clear fault**.

### STOP lokal dan perubahan batas duty (perbaikan R6/R7)

Gunakan dashboard dan sketsa dari revisi yang sama. Versi sebelum dan sesudah perbaikan sama-sama bertuliskan D2.1.

Saat tombol D26 menghentikan motor dalam sesi remote, dashboard membatalkan perintah tertunda dan eksperimen, lalu mengirim STOP untuk mengonfirmasi penerimaan event. Rekaman manual tetap aktif. Lepaskan tombol, tunggu IDLE, duty nol dan poros berhenti. Mulai lagi hanya dengan tindakan baru. Jika muncul `LOCKED LOCAL_STOP` setelah tombol dilepas, pastikan motor berhenti lalu putuskan dan hubungkan kembali. Protokol v1 tetap memakai frame yang sama.

Setelah firmware menerima penurunan batas duty, keluaran mengikuti batas baru paling lambat pada tick kontrol berikutnya, termasuk saat ramp dan perpindahan ke OL. Menaikkan batas kembali tidak memulihkan nilai PWM manual lama secara otomatis.

## Memilih eksperimen

Mulai dari IDLE setelah poros berhenti dan rekaman manual selesai. Aplikasi merekam setiap ulangan otomatis.

| Tombol | Kapan dipakai |
|---|---|
| **Benchmark 3×** | Uji satu mode tiga kali untuk melihat konsistensi respons. Arah selalu CW. Baseline 6 detik, lalu step 12 detik. |
| **5 mode × 3** | Jalankan 15 ulangan dalam blok mode yang diacak. Semua memakai satu set gain dari panel. Untuk gain berbeda, jalankan Benchmark tiap mode secara terpisah. |
| **Step ID + SIMC 3×** | Ukur respons naik dan turun dalam OL untuk mencari model motor. Arah mengikuti pilihan. Bawaan 5 → 15 → 5%, tiap fase 6 detik. |
| **Terapkan usulan** | Hanya jika ada hasil SIMC yang valid. Periksa prediksi, tunggu IDLE dan konfirmasi untuk mengirim gain serta mode PI/PID. START tetap terpisah. |

**Batas Benchmark (3A).** Target bawaan **200 → 450 RPM**. Untuk P, PI, PD, PID dan paket lima mode, perkiraan maksimum = batas duty (%) × 40 RPM/%. Pada 15%, step 541–600 RPM memunculkan peringatan, di atas 600 RPM ditolak. Nilai 540 RPM tepat belum memicu peringatan batas. Perkiraan ini berasal dari rig lab. Beban dapat memengaruhi kecepatan yang tercapai. Step RPM harus lebih tinggi dari baseline. OL tunggal dan Step ID memakai step duty sesuai batas.

**Membaca tabel (4A).** Tiap ulangan yang berhasil dianalisis menambah satu baris. Setelah tiga ulangan muncul rerata ± simpangan baku. Rise menunjukkan waktu naik, OS menunjukkan seberapa jauh respons melampaui nilai akhir dan Settling menunjukkan waktu hingga respons stabil. RPM akhir adalah rerata dua detik terakhir. Untuk OL, tanda **—** pada Error (RPM), IAE dan TV duty memang disengaja karena masukan OL berupa duty. Mode tertutup juga menampilkan selisih target, akumulasi besar error dan total perubahan duty. Jika Ki = 0 pada PI/PID atau Kd = 0 pada PD/PID, aplikasi memperingatkan bahwa aksi terkait tidak aktif. Eksperimen tetap bisa berjalan.

**Tuning rig ini dilakukan manual.** Bandingkan hasil Benchmark PI sebelum dan sesudah mengubah satu gain. Pada uji 15 Desember, tiga Step ID selesai tetapi keenam fit ditolak. Perkiraan konstanta waktu motor sekitar 17 ms, lebih pendek dari interval sampel 20 ms. Tidak ada usulan untuk diterapkan. Ambang analisis tetap berlaku. Rincian preset dan baseline tambahan ada di [ringkasan proyek](RINGKASAN_PROYEK.md).

## Hasil di `runs/`

Setiap rekaman dashboard menghasilkan CSV berisi 13 kolom F dan `session` serta metadata `.json` dengan nama dasar sama. Benchmark yang berhasil dianalisis juga menghasilkan `.metrics.json`. Kunci metrik lama dipertahankan termasuk untuk OL.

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

## Pemasangan firmware dan pemeriksaan rig

- Cocokkan D2/D3 driver IBT-2, encoder D50/D52, rotary D24/D25 dan tombol D26. Verifikasi tegangan sinyal terhadap batas I/O Due 3,3 V sebelum memasang shield. Isolasi fisik A0 keypad. Matikan catu motor saat merangkai dan upload.
- Periksa arah dari sisi poros yang sama, tanda RPM, CPR 800 dan ESIGN −1. Verifikasi rating motor dan batas arus catu. V/I dan energi masih indikatif. Gunakan proteksi arus perangkat lunak hanya setelah kalibrasi.
- D1 tersedia sebagai pembanding. Kompilasi sendiri `firmware/DriveLab/DriveLab.ino`. Tutup aplikasi yang memakai port. Di Arduino IDE pasang **Arduino SAM Boards (32-bits ARM Cortex-M3)**, **Encoder** dan **LiquidCrystal**, pilih **Arduino Due (Programming Port)** dan port yang sesuai, lalu Upload. Alternatif Arduino CLI berikut memakai contoh COM10.

~~~powershell
arduino-cli core update-index
arduino-cli core install arduino:sam@1.6.12
arduino-cli lib install Encoder@1.4.4 LiquidCrystal@1.0.7
arduino-cli compile --fqbn arduino:sam:arduino_due_x_dbg --output-dir build firmware\DriveLab
arduino-cli upload -p COM10 --fqbn arduino:sam:arduino_due_x_dbg --input-dir build firmware\DriveLab
~~~

## Operasi firmware dan telemetri

Ticks 20 ms, RPM berbasis Δt sebenarnya. PID paralel ternormalisasi memakai error RPM/40, derivatif PV terfilter, conditional integration, dan keluaran satu arah terbatas. Filter default 60 ms. Tombol rotary lokal menghentikan motor (D2.1: harus LOW stabil 30 ms, lalu firmware mengirim `E,STOP,L` yang ditampilkan dashboard dan dicatat di JSON rekaman), tahan ≥800 ms saat IDLE/LOCAL untuk START. Putaran rotary mengubah setpoint (50 RPM/detent) atau duty OL (1%/detent). LCD berganti tampilan secara otomatis, keypad A0 dinonaktifkan. Mode awal lokal OL dan PWM nol. Selama remote, hanya STOP lokal diterima.

Konfigurasi kalibrasi volatil. Tombol **Kalibrasi Arus** (saat IDLE, poros diam) mengukur arus selama 1 s, menggeser `IOFF` supaya arus terbaca 0, mengirim `CAL IOFF`, lalu menyimpannya ke `calibration.json` agar dikirim ulang setiap terhubung. Kepekaan `ISENS` tetap harus diisi sesuai varian ACS712 (5 A: 185 mV/A, 20 A: 100, 30 A: 66, dikali 3,3/5 bila keluaran sensor dibagi ke 3,3 V) dan dicek dengan multimeter. Untuk proteksi arus, kirim `cal IOFF <mV>`, `cal ISENS <mV/A>`, lalu `cal ILIM <mA>` di shell saat IDLE. Membuka kembali Programming Port dapat mereset nilai ke bawaan. Untuk pengujian dengan kalibrasi melalui GUI, letakkan `calibration.json` di samping README sebelum menghubungkan. Contoh minimal `{"CPR":800,"ESIGN":-1}`. Gunakan angka hasil pengukuran untuk VK, IOFF, ISENS, OVS, dan ILIM. UMAX di GUI menggunakan batas duty yang diatur operator. Saat membalik arah di RUNNING, firmware menurunkan duty ke nol. Duty harus nol dan kecepatan absolut di bawah 30 RPM selama 15 tick berturut-turut (300 ms) sebelum arah berganti (`firmware/DriveLab/drivelab_core.h:128–134`). Timeout 5 s dan fault lain terkunci. Perintah STOP menghentikan tes dan memulai ramp ke nol.

Alat probe mendukung D1/D2. Lepaskan koneksi dashboard sebelum menjalankan shell atau logger berikut.

~~~powershell
.\.venv\Scripts\python.exe tools\drivelab_probe.py shell --port COM10
.\.venv\Scripts\python.exe tools\drivelab_probe.py log --port COM10 --seconds 30 --out log.csv
.\.venv\Scripts\python.exe tools\log_stats.py log.csv
~~~

CSV mempertahankan 13 kolom F, ditambah session. Logger membagi sesi saat BOOT atau diskontinuitas. seq 16-bit dan t_us 32-bit boleh rollover. log_stats menghitung sesi terakhir bila ada reset dan menangguhkan hitungan CPR lintas sesi. GUI menutup run aktif saat reset/putus. Hubungkan kembali untuk memulai rekaman baru.

## Model SIMC

SIMC PI memakai Kc=τ/[K(τc+θe)], Ti=min(τ,4(τc+θe)), θe=θ+Ts/2. Untuk PID digunakan improved SIMC bentuk seri Td=θe/3, lalu dikonversi ke paralel: Kp=Kc(1+Td/Ti), Ki=Kc/Ti, Kd=Kc·Td. Preset memakai τc/θe=1,2,4. Prediksi memakai plant linier lokal pada langkah 1 ms, kontrol diskret 20 ms dengan Tf, saturasi dan AW. Respons fisik dekat deadband atau saturasi perlu dibandingkan terhadap log. Referensi metode: Skogestad (2003), *Simple analytic rules for model reduction and PID controller tuning*, dan Grimholt & Skogestad, *Optimal PID-Control for First Order Plus Time Delay Systems & Verification of the SIMC Rules* (2013), https://skoge.folk.ntnu.no/publications/2013/grimholt-pid-npc/ .

## Uji PC di Windows

Jalankan dari folder proyek setelah instalasi dengan `Mulai.cmd`. Gunakan PowerShell, Python dari `.venv` dan `g++` di PATH. Tidak perlu membuka COM10. Uji GUI memakai port palsu dan mengisolasi lokasi kunci aplikasi (`tests/test_gui.py:622`). Jika dashboard sedang terbuka, gunakan juga TEMP/TMP terpisah untuk proses uji seperti di bawah. Perintah ini memulihkan pengaturan terminal saat selesai.

~~~powershell
$py = '.\.venv\Scripts\python.exe'
$oldTemp, $oldTmp = $env:TEMP, $env:TMP
$dir = New-Item -ItemType Directory -Path (Join-Path $oldTemp ([guid]::NewGuid().ToString()))
try {
    $env:TEMP = $env:TMP = $dir.FullName
    & $py -m unittest discover -s app -p "test_*.py"
    & $py tests\test_worker.py
    & $py tests\test_gui.py
    & $py tests\test_analysis.py
    & $py tests\bench_table.py
    & $py tests\id_sequence.py
    g++ -std=c++11 tests\core.cpp -o "$($dir.FullName)\core.exe"
    if ($LASTEXITCODE -eq 0) { & "$($dir.FullName)\core.exe" }
    g++ -std=c++11 tests\fixes.cpp -o "$($dir.FullName)\fixes.exe"
    if ($LASTEXITCODE -eq 0) { & "$($dir.FullName)\fixes.exe" }
} finally {
    $env:TEMP, $env:TMP = $oldTemp, $oldTmp
}
~~~

Periksa hasil setiap perintah. Pesan `Gagal menutup CSV: flush gagal` berasal dari simulasi kegagalan tulis di uji GUI. Pastikan hasil akhirnya `OK`. `id_sequence.py` membaca dua CSV ID tanggal 11 Desember dari `runs/`.

## Uji tambahan di Linux atau WSL

Gunakan lingkungan Python dengan dependensi proyek dan `g++`. Fixture hanya untuk pengujian. Skrip sanitizer memeriksa D1, sedangkan `core.cpp` dan `fixes.cpp` memeriksa D2. Regresi D2 mencakup STALL pada batas 15%, perpindahan ke OL tanpa lonjakan ke PWM lama dan penolakan PWM di atas batas.

~~~sh
export QT_QPA_PLATFORM=offscreen
python -m unittest discover -s app -p 'test_*.py'
python tests/test_worker.py
python tests/test_gui.py
python tests/test_analysis.py
python tests/bench_table.py
python tests/id_sequence.py
g++ -std=c++11 tests/core.cpp -o /tmp/dlcore && /tmp/dlcore
g++ -std=c++11 tests/fixes.cpp -o /tmp/dlfix && /tmp/dlfix
ASAN_OPTIONS=detect_leaks=0 sh firmware/tests/run_tests.sh
g++ -std=c++11 -Ifirmware/tests/sim firmware/tests/sim/drive_main.cpp -o /tmp/dl_sim
python tests/end_to_end.py /tmp/dl_sim ID
python tests/end_to_end.py /tmp/dl_sim BENCH
python tests/serial_gui.py /tmp/dl_sim
~~~

Uji PC tidak membuktikan perilaku USB atau motor nyata. Lihat [bukti lab dan batas verifikasi](RINGKASAN_PROYEK.md#10-status-verifikasi-di-hardware).
