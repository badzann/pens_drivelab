# PENS DriveLab

Firmware D2.0 untuk Arduino Due Programming Port dan aplikasi Windows Python 3.12. D2 dikembangkan dari D1 dan mempertahankan protokol serial v1 pada 115200 baud. Sketsa aktif berada di `firmware/DriveLab/DriveLab.ino`. D1 asli disertakan di folder firmware sebagai pembanding. Binary hasil kompilasi D2 ada di `build/DriveLab.ino.bin`.

## Upload dan jalankan

1. Ekstrak ZIP, buka PowerShell **di dalam folder pens_drivelab**. Tutup aplikasi atau Serial Monitor yang memakai COM10. Matikan catu motor selama upload.
2. Dengan Arduino IDE, pasang board **Arduino SAM Boards (32-bits ARM Cortex-M3)**, library **Encoder** dan **LiquidCrystal**. Buka sketsa aktif, pilih **Arduino Due (Programming Port)** serta port yang sesuai, lalu Upload. Dengan Arduino CLI, perintah ekuivalennya:

~~~powershell
arduino-cli core update-index
arduino-cli core install arduino:sam@1.6.12
arduino-cli lib install Encoder@1.4.4 LiquidCrystal@1.0.7
arduino-cli compile --fqbn arduino:sam:arduino_due_x_dbg --output-dir build firmware\DriveLab
arduino-cli upload -p COM10 --fqbn arduino:sam:arduino_due_x_dbg --input-dir build firmware\DriveLab
~~~

3. Dengan Python 3.12 di PATH, jalankan:

~~~powershell
.\Mulai.cmd
~~~

Peluncur membuat .venv dan memasang dependensi. Lakukan instalasi pertama sebelum ke lab bila koneksi internet di sana terbatas. Untuk menjalankan lagi secara langsung:

~~~powershell
.\.venv\Scripts\python.exe app\dashboard.py
~~~

4. Pilih COM10 dan klik **Hubungkan / putus**. Tunggu IDLE. Pilih OL, arah, dan duty. **START** mengirim parameter lalu meminta firmware memulai motor. STOP dapat ditekan kapan saja. Indikator menampilkan state aktual, arah, mode, RPM bertanda, dan duty aktual. Plot PV menunjukkan kecepatan menurut arah terpilih. **Terapkan kontrol** memperbarui parameter. Saat running, perubahan batas duty memerlukan STOP dan apply di IDLE.

## Checklist satu sesi lab

- [ ] Cocokkan pin D2/D3 driver IBT-2 dengan rig D1, encoder D50/D52, rotary D24/25 dan tombol D26. Verifikasi tegangan sinyal terhadap batas I/O Due 3,3 V sebelum menyambungkan shield. Isolasi fisik A0 keypad sesuai G1. Pertahankan catu motor mati saat memasang rangkaian.
- [ ] Default 800 CPR, ESIGN −1. Verifikasi RPM bertanda dan arah fisik dari sisi poros yang sama. Uji OL 15% kedua arah, STOP sampai IDLE, duty nol, dan poros berhenti. Uji reversing bertahap sesuai kondisi mekanis rig. Uji putus komunikasi dengan daya dan supervisor lab terkendali. Setelah COMM, hubungkan ulang dan Clear fault saat poros berhenti. Aplikasi tidak melanjutkan eksperimen setelah reset.
- [ ] Konfirmasi rating motor, batas arus catu dan pembacaan V/I. Hanya titik 15% dir 0 yang terverifikasi dari sesi D1. Batas awal D2 15% berlaku pada OL dan semua kontrol tertutup. Tetapkan limit baru dari hasil uji bertahap. Angka V/I dan energi bersifat indikatif. Proteksi arus perangkat lunak diaktifkan hanya lewat CAL ILIM dalam mA setelah kalibrasi G3/G4.
- [ ] Uji P kecil, lalu PI pada setpoint yang dapat dicapai di bawah batas duty. STOP/FAULT dan perubahan mode harus terlihat di telemetri. Pastikan tersimpan CSV dan JSON di folder runs. Bila dashboard dan probe bergantian, tutup koneksi serial sebelumnya.
- [ ] Gunakan kurva statis untuk menentukan duty baseline/step mode OL dan RPM benchmark yang dapat dicapai. Ulang untuk CW/CCW. Sebelum benchmark standar lakukan warm-up 90 s di 1500 RPM jika sudah tervalidasi, kemudian STOP. Protokol default 1000 → 2500 RPM memerlukan headroom. Jika hanya 15% yang tervalidasi, sesuaikan target, atau tunda benchmark penuh.
- [ ] Benchmark 3× menjalankan mode terpilih. Tombol **5 mode × 3** mengacak blok mode dan menjalankan tiga ulangan per mode memakai nilai Kp/Ki/Kd dari panel. Untuk gain khusus tiap mode jalankan terpisah. Baseline 6 s dan step 12 s. Hasil ulangan ditumpuk pada grafik dan metrik disimpan per run. Untuk OL, masukkan duty hasil invers kurva statis untuk kedua target RPM.
- [ ] Step ID hanya dari IDLE. Isi duty dasar dan step di atas deadband, durasi ≥ max(3 s, 5τ), lalu pilih PI/PID serta preset. Untuk tiga titik operasi, isi dua baseline tambahan dipisahkan koma (satuan %). Besar step tetap sama untuk semua titik. Setiap titik diuji naik dan turun tiga kali. Aplikasi memilih titik terdekat 2000 RPM di antara titik yang diuji. Fit ditolak bila R² < 0,95, CV τ ≥ 15%, data terputus atau perubahan terlalu kecil. Periksa usulan dan kurva prediksi sebelum klik **Terapkan usulan**. START terpisah. Benchmark berikutnya dapat dibandingkan dengan prediksi di grafik yang sama.

## Operasi firmware dan telemetri

Ticks 20 ms, RPM berbasis Δt sebenarnya. PID paralel ternormalisasi memakai error RPM/40, derivatif PV terfilter, conditional integration, dan keluaran satu arah terbatas. Filter default 60 ms. Tombol rotary lokal menghentikan motor, tahan ≥800 ms saat IDLE/LOCAL untuk START. Putaran rotary mengubah setpoint (50 RPM/detent) atau duty OL (1%/detent). LCD berganti tampilan secara otomatis, keypad A0 dinonaktifkan. Mode awal lokal OL dan PWM nol. Selama remote, hanya STOP lokal diterima.

Konfigurasi kalibrasi volatil. Untuk proteksi arus, kirim `cal IOFF <mV>`, `cal ISENS <mV/A>`, lalu `cal ILIM <mA>` di shell saat IDLE. Membuka kembali Programming Port dapat mereset nilai ke bawaan. Untuk pengujian dengan kalibrasi melalui GUI, letakkan `calibration.json` di samping README sebelum menghubungkan. Contoh minimal `{"CPR":800,"ESIGN":-1}`. Gunakan angka hasil pengukuran untuk VK, IOFF, ISENS, OVS, dan ILIM. UMAX di GUI menggunakan batas duty yang diatur operator. Perubahan arah di RUNNING menurunkan duty, menunggu 5 tick pelan dan dwell 200 ms. Timeout 5 s dan fault lain terkunci. Perintah STOP menghentikan tes dan memulai ramp ke nol.

Alat probe kompatibel dengan D1/D2 (shell dan logger). Contoh:

~~~powershell
.\.venv\Scripts\python.exe tools\drivelab_probe.py shell --port COM10
.\.venv\Scripts\python.exe tools\drivelab_probe.py log --port COM10 --seconds 30 --out log.csv
.\.venv\Scripts\python.exe tools\log_stats.py log.csv
~~~

CSV mempertahankan 13 kolom F, ditambah session. Logger membagi sesi saat BOOT atau diskontinuitas. seq 16-bit dan t_us 32-bit boleh rollover. log_stats menghitung sesi terakhir bila ada reset dan menangguhkan hitungan CPR lintas sesi. GUI menutup run aktif saat reset/putus. Hubungkan kembali untuk memulai rekaman baru.

## Model dan uji software

SIMC PI memakai Kc=τ/[K(τc+θe)], Ti=min(τ,4(τc+θe)), θe=θ+Ts/2. Untuk PID digunakan improved SIMC bentuk seri Td=θe/3, lalu dikonversi ke paralel: Kp=Kc(1+Td/Ti), Ki=Kc/Ti, Kd=Kc·Td. Preset memakai τc/θe=1,2,4. Prediksi memakai plant linier lokal pada langkah 1 ms, kontrol diskret 20 ms dengan Tf, saturasi dan AW. Respons fisik dekat deadband atau saturasi perlu dibandingkan terhadap log. Referensi metode: Skogestad (2003), *Simple analytic rules for model reduction and PID controller tuning*, dan Grimholt & Skogestad, *Optimal PID-Control for First Order Plus Time Delay Systems & Verification of the SIMC Rules* (2013), https://skoge.folk.ntnu.no/publications/2013/grimholt-pid-npc/ .

Source fixture dipakai oleh test harness. GUI pengguna hanya membuka port serial fisik. Perintah uji di Linux dari folder proyek:

~~~sh
(cd app && python -m unittest test_protocol)
python tests/test_analysis.py
g++ -std=c++11 tests/core.cpp -o /tmp/dlcore && /tmp/dlcore
ASAN_OPTIONS=detect_leaks=0 sh firmware/tests/run_tests.sh
g++ -std=c++11 -Ifirmware/tests/sim firmware/tests/sim/drive_main.cpp -o /tmp/dl_sim
python tests/end_to_end.py /tmp/dl_sim ID
python tests/end_to_end.py /tmp/dl_sim BENCH
~~~

Build target dan uji PC menggunakan Linux. Upload fisik, perilaku Windows/COM10, RPM, batas arus, pembalikan arah, STOP akhir, serta gain hasil tuning nyata memerlukan sesi lab.

Untuk memeriksa jalur pyserial ke GUI pada pseudo-terminal Linux, jalankan `python tests/serial_gui.py /tmp/dl_sim` setelah membangun fixture. Uji ini mencakup putaran dua arah, STOP akhir ke IDLE, dan CSV. Jika pengujian identifikasi atau benchmark ditolak saat terjadi jitter besar atau kehilangan frame, file mentah tetap tersimpan untuk diperiksa.

## Catatan review (Claude)
- `build/DriveLab.ino.bin` bawaan paket asli dihapus: tidak bisa diverifikasi. Kompilasi sendiri dari `firmware/DriveLab/DriveLab.ino`.
- Perbaikan firmware: STALL kini memakai ambang min(30%, 80% UMAX) agar bisa terpicu pada batas default 15%; MODE ke OL tidak lagi melompat ke nilai PWM lama; pesan error PWM disesuaikan. Uji regresi: `g++ -std=c++11 tests/fixes.cpp -o /tmp/dlfix && /tmp/dlfix`.
- Belum dijalankan di sandbox: GUI (PySide6), kompilasi Due, perangkat keras.
