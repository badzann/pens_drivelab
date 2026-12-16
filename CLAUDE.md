# PENS DriveLab — instruksi proyek

Kontrol kecepatan motor DC loop tertutup. Firmware PID di Arduino Due, aplikasi desktop Python 3.12 (PySide6 + pyqtgraph) di Windows. Tugas akhir praktikum Sistem Pengaturan Komputer (PENS).

Rincian lengkap ada di `RINGKASAN_PROYEK.md`. Kalau ringkasan berbeda dengan kode, yang benar adalah kode.

## Status saat ini
- Firmware D2.1 dan protokol v1 **dibekukan**. Jangan diubah tanpa izin eksplisit. D2.1 = D2.0 + `CAL UMAX` saat RUNNING + frame W pengukuran PWM D3 + debounce tombol D26 dengan event `E,STOP,L` (izin Haekal 16-12-2026).
- Rebuild desktop B1–B4 sudah diterapkan. B5–B10 lulus uji PC dan review. Bukti lab C1 berasal dari B6.
- Tambahan 16–17 Desember, semuanya di `origin/main` sampai `9250968` dan lulus uji PC: port otomatis, R6/R7 (kunci STOP lokal, potong UMAX), kalibrasi nol arus, panel PWM, grafik geser/zoom dengan waktu kecepatan/duty disamakan, Replay CSV offline saat CSV dijatuhkan ke jendela. Dokumen diselaraskan per `9250968`.

## Struktur
- `firmware/DriveLab/` — DriveLab.ino (hardware), drivelab_core.h (logika, bisa diuji di PC), drivelab_proto.h
- `app/` — dashboard.py (GUI), replay.py (Replay CSV offline), serial_worker.py (antrean perintah), experiment.py (eksperimen dan Recorder), style.py dan icons/ (tampilan), protocol.py, analysis.py (FOPDT, SIMC, metrik, prediksi), test_protocol.py
- `tools/` — drivelab_probe.py (Link serial + CLI), timeline.py, log_stats.py
- `tests/` — core.cpp, fixes.cpp, fake_port.py, gui_fixture.py, test_worker.py, test_gui.py, test_analysis.py, bench_table.py, id_sequence.py, end_to_end.py, serial_gui.py
- `runs/` — data eksperimen nyata (CSV 13 kolom F + session, JSON). Jangan dihapus atau diubah.

## Perangkat keras
Arduino Due, Programming Port (COM10, 115200; membuka port membuat Due reset). Driver IBT-2/BTS7960 (DIR=D2, PWM=D3). Encoder D50/D52, CPR 800, ESIGN −1. Tegangan A10, arus ACS712 A11 (titik nol bisa dikalibrasi dari dashboard, ISENS dan arus nominal belum diukur). Catu 24 V.

## Protokol v1 (ringkas)
`$payload*XX\n`, XOR, maks 120 byte. MCU→PC: F (50 Hz), S, I, A, E, W (D2.1, PWM terukur, 10 Hz). PC→MCU: `C,id,VERB,...` dan `H` (heartbeat 5 Hz, timeout 1000 ms). Perintah huruf besar, case-sensitive. Detail di ringkasan bagian 5.

## Fakta hardware
- Terverifikasi pada rig lab dengan batas 15% — koneksi, telemetri, OL CW/CCW, reversing, STOP manual, CSV, P, PI, Benchmark P dan PI. Pada C1 (`e3c1268`), PI 450 RPM dengan Kp 0,5 dan Ki 1 mencapai 448,6 ± 14,6 RPM. Benchmark PI 200 → 450 selesai tiga kali.
- H1 — **5 mode × 3** selesai dengan Ki = Kd = 0. Efek derivatif belum terbukti. Duty 15% ≈ 600 RPM memberi perkiraan kasar 40 RPM/%.
- Step ID C1 — tiga ulangan lengkap, enam fit ditolak, tanpa usulan SIMC. Perkiraan τ ≈ 17 ms dari rise OL lebih kecil dari Ts 20 ms. Keputusan Haekal adalah tuning manual lewat Benchmark. Fitur dan ambang fit tetap.
- C2–C3 (15-12) — STOP di tengah Benchmark (`user_stop`) dan alasan akhir B8 terbukti dari JSON. Cabut USB menutup rekaman dengan `disconnected`.
- 16-12, modul pinjaman (ESIGN 1 di `calibration.json`) — PWM D3 terukur 1000 Hz sesuai pemetaan driver, STOP D26 tercatat `E,STOP,L` tanpa START ulang, UMAX turun langsung berlaku. Sensor arus modul itu tidak melihat arus motor.
- Belum terverifikasi dari data lab — penolakan 700 RPM, motor berhenti saat USB dicabut, STOP D26 saat Benchmark, STALL nyata, V/I, ISENS, ILIM, arus nominal, duty di atas 15%, peringatan B7, tampilan 16–17 Desember di rig sendiri. Versi firmware di board saat uji 16-12 belum teridentifikasi pasti.

## Perintah uji (Windows)

Jalankan dari folder proyek setelah instalasi dengan `Mulai.cmd`. Gunakan PowerShell, Python dari `.venv` dan `g++` di PATH. Tidak perlu membuka COM10. Uji GUI memakai port palsu dan mengisolasi lokasi kunci aplikasi (`tests/test_gui.py`, `test_single_instance`). Jika dashboard sedang terbuka, gunakan juga TEMP/TMP terpisah untuk proses uji seperti di bawah. Perintah ini memulihkan pengaturan terminal saat selesai.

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

Uji integrasi `end_to_end.py` dan `serial_gui.py` memerlukan POSIX (Linux/WSL). Keputusan Haekal 16-12: tidak dijalankan untuk proyek ini. Perintah lengkap ada di README.

## Aturan kerja
- Bukti dulu. Pisahkan fakta dan tafsiran. Bedakan implemented / tested / verified.
- Jangan klaim hasil uji yang tidak dijalankan.
- Perubahan kecil dan terarah. Tanpa refactor, fitur, abstraksi, fallback, atau dependensi yang tidak diminta.
- Jalankan semua uji PC setelah setiap perubahan. Bug baru diperbaiki dengan uji regresi yang gagal sebelum fix.
- Tidak ada operasi serial yang memblok thread GUI.
- Batas duty default 15%. Jangan menyarankan lebih tanpa data arus motor.
- STOP harus selalu terlihat dan berfungsi.
- Tidak ada mode simulasi di aplikasi pengguna. Fixture hanya untuk uji.
- Format berkas `runs/` lama harus tetap terbaca.
- Tanya dulu sebelum keputusan arsitektur, perubahan firmware/protokol, atau tindakan yang menghapus data.
- Commit git setiap tahap yang lulus uji.
