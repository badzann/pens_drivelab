# PENS DriveLab — konteks proyek

Kontrol kecepatan motor DC loop tertutup. Firmware PID di Arduino Due, aplikasi desktop Python (PySide6 + pyqtgraph) di Windows. Tugas akhir praktikum Sistem Pengaturan Komputer (PENS).

## Struktur
- firmware/DriveLab/ : DriveLab.ino, drivelab_core.h (logika murni, bisa diuji di PC), drivelab_proto.h
- firmware/tests/    : host_test.cpp, sim/ (Arduino palsu + plant orde-1)
- app/               : dashboard.py (GUI), protocol.py, analysis.py (FOPDT, SIMC)
- tools/             : drivelab_probe.py (Link serial), timeline.py
- tests/             : core.cpp, fixes.cpp, test_analysis.py, end_to_end.py

## Perangkat keras
Arduino Due, port Programming (COM10, 115200). Driver IBT-2/BTS7960 (DIR=D2, PWM=D3). Encoder motor D50/D52, CPR 800, ESIGN -1. Sensor tegangan A10, arus ACS712 A11. Catu 24 V.

## Protokol v1
Frame `$payload*XX\n` (XOR). MCU->PC: F (50 Hz, 13 field), S, E, A, I. PC->MCU: C, H (heartbeat 5 Hz, timeout 1000 ms). Perintah huruf besar, case-sensitive.

## Fakta terverifikasi di hardware
- Batas duty 15% -> sekitar 600 RPM (±40 RPM per %).
- Open-loop, arah CW/CCW, reversing, mode P dan PI (saturasi) sudah diamati.
- Belum terverifikasi: PI mengikuti setpoint yang bisa dicapai, PID, Benchmark, Step ID + SIMC, watchdog cabut USB, STALL, kalibrasi V/I, arus nominal motor, duty di atas 15%.

## Aturan kerja
- Bukti dulu: jangan ubah kode berdasarkan teori yang belum diverifikasi. Bedakan implemented / tested / verified.
- Perubahan kecil dan terarah. Jangan refactor yang tidak diminta.
- Jangan klaim hasil uji yang tidak dijalankan. Kompilasi Due dan GUI tidak bisa dijalankan di sandbox.
- Setiap perubahan firmware: jalankan uji host (g++ -std=c++11 tests/core.cpp, tests/fixes.cpp, firmware/tests/run_tests.sh).
- Jangan menyarankan duty > 15% tanpa data arus motor.
- Tidak ada mode simulasi di aplikasi; fixture hanya untuk uji software.
