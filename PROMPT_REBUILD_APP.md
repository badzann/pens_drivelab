# Prompt: bangun ulang aplikasi desktop PENS DriveLab

Baca dulu `CLAUDE.md`, `RINGKASAN_PROYEK.md`, dan kode di `app/` serta `tools/`. Kalau ringkasan berbeda dengan kode, yang benar adalah kode. Jangan menulis kode sebelum rencana di Tahap 1 saya setujui.

## Tujuan

Bangun ulang **aplikasi desktop** (`app/`) supaya lebih responsif, sederhana, mudah dipahami, dan rapi secara visual. Perilaku yang sudah verified di hardware tidak boleh berubah.

**Di luar cakupan:**
- Firmware (`firmware/`) dan protokol v1 tidak diubah. Kalau menurutmu perlu diubah, tulis alasannya dan tanya dulu.
- Tidak ada fitur baru selain yang tercantum di bawah. Tidak ada mode simulasi, laporan otomatis, database, login, pengaturan tema, atau dependensi baru di luar `requirements.txt`.

## Masalah yang harus diselesaikan

1. **GUI membeku.** `Link.command` memblok thread GUI sampai sekitar 0,75 s per perintah, dan `apply()` mengirim 6–8 perintah berurutan. Pindahkan semua I/O serial ke satu worker thread (`QThread` atau thread + antrean). GUI hanya mengirim permintaan dan menerima hasil lewat signal. Tidak boleh ada `sleep` atau penantian ack di thread GUI.
2. **Dua instance aplikasi.** Cegah dengan `QLockFile`, beri pesan jelas kalau aplikasi sudah terbuka.
3. **Target benchmark tidak tercapai.** Default 1000→2500 RPM mustahil pada batas 15% (sekitar 600 RPM). Ganti default ke nilai yang bisa dicapai, dan tolak atau beri peringatan sebelum mulai kalau target melebihi perkiraan `batas_duty × 40 RPM/%`.
4. **Metrik benchmark OL.** Metrik error/IAE dihitung terhadap target RPM, padahal OL dikendalikan duty. Usulkan penanganan yang jujur (misalnya tampilkan hanya rise/settling/RPM akhir untuk OL) dan tanyakan pilihanku.

Poin lain di bagian 11 ringkasan (DIR 0 pada BENCH, durasi fase tetap, kalibrasi volatil) dibiarkan seperti sekarang kecuali kamu menemukan bukti bahwa itu bug.

## Fitur yang wajib tetap ada

Sesuai bagian 12 ringkasan: koneksi + heartbeat 5 Hz, kontrol manual (mode, arah, SP, PWM, batas duty, Kp/Ki/Kd, filter D, AW), satu tombol START/STOP, Clear fault, plot live PV/SP/duty, rekam CSV + JSON (format `runs/` lama tetap terbaca), Benchmark 3×, 5 mode × 3, Step ID + SIMC 3× (baseline tambahan, preset τc), prediksi (opsi kuantisasi), Terapkan usulan dengan konfirmasi, tabel metrik per ulangan + rerata. Aplikasi berhenti dan tidak melanjutkan eksperimen setelah MCU reset atau koneksi putus.

Pakai ulang `protocol.py`, `analysis.py`, `timeline.py`, dan logika `Link` sejauh masuk akal. Yang dibangun ulang terutama struktur GUI dan lapisan I/O.

## Prinsip tampilan

- **Satu jendela, tiga area:** header (port, Hubungkan, badge status berwarna, tombol START/STOP besar yang selalu terlihat), panel kontrol kiri, area kanan dengan tab **Live** dan **Eksperimen**.
- **Hierarki jelas:** angka RPM dan state paling menonjol. Isian dikelompokkan (Gerak, Kontroler, Batas). Isian yang tidak berlaku disembunyikan atau dinonaktifkan: PWM manual hanya untuk OL, Kp/Ki/Kd sesuai mode.
- **Umpan balik langsung:** tombol nonaktif dan menampilkan status sibuk selama perintah berjalan. Pesan error muncul dekat sumbernya atau di bar status yang jelas, bukan disembunyikan.
- **Tema gelap industrial** yang tenang: satu warna aksen, merah hanya untuk STOP dan fault, kuning untuk peringatan. Jarak dan ukuran huruf konsisten. Animasi ringan pada klik dan hover, tanpa animasi yang menghambat.
- **Bahasa UI:** Indonesia, singkat. Setiap istilah teknis yang tidak jelas diberi tooltip satu kalimat.
- **Performa plot:** perbarui plot maksimal ~25 fps dan batasi jumlah titik, terpisah dari laju telemetri 50 Hz.
- Tetap bisa dipakai di layar laptop 1366×768 tanpa tombol penting tergulung keluar.

## Cara kerja

**Tahap 1 – Rencana (jangan menulis kode).** Berikan: struktur file baru, desain thread/antrean dan alur signal, sketsa layout (ASCII cukup), daftar perilaku lama yang dipertahankan, jawaban untuk masalah 1–4, dan risiko. Tunggu persetujuanku.

**Tahap 2 – Implementasi bertahap.** Urutan: lapisan I/O + uji, lalu kontrol manual + plot, lalu rekam CSV, lalu eksperimen. Setelah tiap tahap jalankan uji yang ada (`app/test_protocol.py`, `tests/test_analysis.py`, `tests/bench_table.py`) dan tambahkan uji untuk lapisan I/O baru (misalnya port palsu yang telat atau tidak pernah membalas ack: GUI harus tetap responsif).

**Tahap 3 – Laporan.** Pisahkan: apa yang diubah, apa yang diuji dan lulus, apa yang tidak bisa diverifikasi tanpa hardware. Beri checklist uji lab singkat dengan kriteria lulus (koneksi, START/STOP, ganti arah, PI di 450 RPM, rekam CSV, Benchmark, Step ID).

## Aturan

- Bukti dulu. Jangan mengklaim hasil uji yang tidak dijalankan.
- Perubahan kecil dan terarah. Jangan menambah abstraksi atau fallback yang tidak diperlukan.
- Jangan menyarankan duty di atas 15% tanpa data arus motor.
- Tanya dulu sebelum keputusan arsitektur besar atau perubahan yang memengaruhi data/berkas lama.
