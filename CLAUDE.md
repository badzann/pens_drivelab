# PENS DriveLab — instruksi proyek

Kontrol kecepatan motor DC loop tertutup. Firmware PID di Arduino Due, aplikasi desktop Python 3.12 (PySide6 + pyqtgraph) di Windows. Tugas akhir praktikum Sistem Pengaturan Komputer (PENS).

Rincian lengkap ada di `RINGKASAN_PROYEK.md`. Kalau ringkasan berbeda dengan kode, yang benar adalah kode.

## Status saat ini
- Firmware D2.0 dan protokol v1 **dibekukan**. Jangan diubah tanpa izin eksplisit.
- Aplikasi desktop sedang **dibangun ulang** mengikuti `PROMPT_REBUILD_APP.md`.

## Struktur
- `firmware/DriveLab/` — DriveLab.ino (hardware), drivelab_core.h (logika, bisa diuji di PC), drivelab_proto.h
- `app/` — dashboard.py, protocol.py, analysis.py (FOPDT, SIMC, metrik, prediksi)
- `tools/` — drivelab_probe.py (Link serial + CLI), timeline.py, log_stats.py
- `tests/` — core.cpp, fixes.cpp, test_analysis.py, bench_table.py, end_to_end.py, serial_gui.py
- `runs/` — data eksperimen nyata (CSV 13 kolom F + session, JSON). Jangan dihapus atau diubah.

## Perangkat keras
Arduino Due, Programming Port (COM10, 115200; membuka port membuat Due reset). Driver IBT-2/BTS7960 (DIR=D2, PWM=D3). Encoder D50/D52, CPR 800, ESIGN −1. Tegangan A10, arus ACS712 A11 (belum dikalibrasi). Catu 24 V.

## Protokol v1 (ringkas)
`$payload*XX\n`, XOR, maks 120 byte. MCU→PC: F (50 Hz), S, I, A, E. PC→MCU: `C,id,VERB,...` dan `H` (heartbeat 5 Hz, timeout 1000 ms). Perintah huruf besar, case-sensitive. Detail di ringkasan bagian 5.

## Fakta hardware
- Verified: koneksi, telemetri, OL CW/CCW, reversing, mode P, PI (saturasi), Benchmark P 200→500 dengan tabel terisi.
- Duty 15% ≈ 600 RPM (±40 RPM/%, dari satu titik ukur).
- Belum: PI mengikuti setpoint yang bisa dicapai, PD/PID, Step ID + SIMC, 5 mode × 3, watchdog cabut USB, STALL nyata, kalibrasi V/I, arus nominal motor, duty > 15%.

## Perintah uji (Windows)
```
.venv\Scripts\python.exe -m unittest discover -s app -p "test_*.py"
.venv\Scripts\python.exe tests\test_analysis.py
.venv\Scripts\python.exe tests\bench_table.py
g++ -std=c++11 tests\core.cpp -o core.exe && core.exe
g++ -std=c++11 tests\fixes.cpp -o fixes.exe && fixes.exe
```
`end_to_end.py` dan `serial_gui.py` butuh POSIX (WSL/Linux); belum bisa di Windows.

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
