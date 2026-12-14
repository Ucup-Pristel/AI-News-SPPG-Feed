# AI-News SPPG Feed

Pemantau laporan media tentang dugaan keracunan terkait Makan Bergizi Gratis (MBG) di Bandung Raya. [SIGMA-B](https://github.com/nrvaa/tpbw) membaca rilis JSON ketika halaman dibuka. Berita baru tidak memerlukan perubahan kode di repo website.

## Menjalankan satu siklus lokal

Siapkan Python 3.12 atau lebih baru, Bash dan akses ke RSS. Jalur utama menggunakan pustaka standar Python. Jalankan dari direktori repo feed.

```sh
scripts/run-monitor.sh state _site
python3 -m http.server 8000 --bind 127.0.0.1 --directory _site
```

Buka [pembaca lokal](http://127.0.0.1:8000/). Direktori `state` menyimpan arsip kerja. Gunakan kembali direktori ini agar riwayat, keputusan model, dan penarikan tersimpan. `_site` khusus hasil publik dan diganti setiap siklus. Jangan gunakan direktori yang berisi berkas lain sebagai tujuan. Skrip lokal tidak melakukan push atau deploy.

Saat memulai tanpa arsip, hasil bergantung pada jangkauan RSS saat itu. Untuk mencoba migrasi dengan salinan Git yang sudah mempunyai `origin/data`, gunakan direktori baru yang terpisah.

```sh
mkdir state-migrasi
git archive origin/data | tar -x -C state-migrasi
scripts/run-monitor.sh state-migrasi _site
```

## Aturan pemilihan

1. Baca judul dan cuplikan RSS dari ANTARA Jabar, detikJabar, Tribun Jabar, Bing News, dan Google News. Daftar kueri tersedia di `config/sources.json`. Pencarian tambahan berjalan saat arsip kosong dan pada jam 01 WIB. Pemantau tidak mengunduh isi halaman artikel.
2. Pastikan ada URL HTTPS langsung ke artikel Kompas, detik, Tempo, ANTARA, Tribun Jabar, Pikiran Rakyat, BeritaSatu, CNN Indonesia, atau Liputan6. Nama penerbit ditentukan dari domain dan pola URL. Tautan agregator tanpa tujuan eksplisit, tag, indeks, dan tanggal terbit yang hilang atau di masa depan dilewati.
3. Lokasi kejadian harus berada di Kota Bandung, Kabupaten Bandung, Kabupaten Bandung Barat, Kota Cimahi, atau Kecamatan Jatinangor, Cimanggung, Sukasari, Tanjungsari, dan Pamulihan di Kabupaten Sumedang. Nama Sumedang saja tidak cukup. Kota asal penulisan, lokasi yang ambigu, dan lokasi campuran tidak dapat dijadikan bukti.
4. Harus ada hubungan yang jelas antara program dan gangguan kesehatan. Satu media yang memenuhi syarat cukup. Pencegahan, pembahasan umum, atau bantahan tidak ditampilkan. Judul dan tautan berisiko memuat identitas ditahan. Cuplikan dibatasi 400 karakter dan disaring sebelum disimpan atau dikirim ke model.
5. Sistem mengelompokkan laporan menggunakan petunjuk waktu, tempat, sekolah, dan korban. Untuk laporan tanpa tanggal kejadian, rentang pencocokan dibatasi empat hari. Tanggal kejadian eksplisit membantu mengaitkan tindak lanjut yang terbit lebih lama. Koreksi tegas yang dapat dikaitkan secara unik menarik kelompok terkait secara otomatis. Identitas penarikan disimpan agar laporan lama tidak muncul kembali.
6. Rilis memuat paling banyak lima kejadian. Urutannya mengikuti tanggal kejadian yang jelas, atau waktu laporan pertama yang diketahui. Artikel terbaru mewakili satu kelompok dan artikel sebelumnya menjadi sumber pendukung. Tidak ada batas umur berita. Jika tidak ada perubahan, rilis tetap sama. Koreksi dan pencabutan dapat mengurangi jumlah kartu.

Status dibatasi pada **Dilaporkan media**, **Dugaan**, dan **Dalam penyelidikan**. Tidak ada panel persetujuan, foto, ringkasan AI, atribusi ke titik SPPG, atau klaim bahwa penyebab sudah dipastikan.

## Gemini opsional

`gemini-3.5-flash-lite` hanya menerima judul dan cuplikan tersaring yang lolos aturan lokal. Hasil harus memuat keputusan terstruktur serta kutipan yang cocok dengan input. Model tidak dapat meloloskan laporan yang ditolak aturan lokal. Keputusan sah disimpan berdasarkan isi teks, model, dan versi kebijakan. Laporan yang belum mendapat keputusan dapat dicoba lagi pada siklus berikutnya.

- `GEMINI_API_KEY` dibaca dari lingkungan proses backend. Jangan menaruh kunci di Git, browser, URL, atau log. Skrip tidak memuat berkas lingkungan secara otomatis.
- Maksimal delapan permintaan per siklus, jeda minimal enam detik, batas waktu jaringan sepuluh detik per permintaan. Tidak ada perpindahan otomatis ke model lain. Untuk target biaya nol, gunakan proyek dengan penagihan nonaktif. Kode tidak bisa memeriksa paket akun.
- Tanpa kunci, ketika layanan gagal, atau ketika kuota habis, aturan cadangan mensyaratkan bukti tambahan tentang korban dan lokasi kejadian. Keputusan sah yang menolak laporan tetap dihormati.

## Kontrak v1.2

`manifest.json` menyimpan `sha256` dan `release`. Berkas `releases/<16 digit awal SHA-256>/top5.json` berisi `schema_version`, `generated_at`, dan `articles`. Hanya rilis aktif yang masuk ke direktori web. Arsip kerja dan riwayat penarikan tidak disalin ke sana.

| Kolom kartu | Keterangan |
| --- | --- |
| `incident_id` | Identitas kelompok untuk deduplikasi |
| `title`, `publisher`, `url`, `source_url` | Judul asli dan tautan artikel utama |
| `published`, `first_reported` | Waktu terbit artikel utama dan laporan paling awal, lengkap dengan zona waktu |
| `incident_date` | Hari kejadian dalam WIB, format YYYY-MM-DD atau null |
| `location`, `status` | Wilayah dan salah satu dari `reported`, `suspected`, `under_investigation` |
| `supporting_sources` | Daftar `publisher`, `url` dan `published` untuk artikel lain, terbaru di atas |

`status.json` berisi waktu pemeriksaan, waktu keberhasilan terakhir, SHA-256 rilis, jumlah entri, keadaan setiap sumber dan penggunaan Gemini. `healthy` berarti seluruh permintaan RSS berhasil, `partial` berarti sebagian berhasil, dan `offline` berarti semuanya gagal. Satu artikel bisa ditemukan beberapa kali. Angka `found` tidak menunjukkan jumlah kejadian. Gangguan total saat arsip kosong menghentikan siklus agar tidak membuat rilis kosong palsu.

## Pengujian dan observasi

```sh
uv sync --frozen --extra dev
.venv/bin/python -m pytest -q
.venv/bin/python -m ai_news_sppg doctor --sources config/sources.json --blocklist config/blocklist.json --publishers config/publishers.json
.venv/bin/python scripts/benchmark.py
```

Tolok ukur offline memakai 20 contoh metadata feed tersaring dan 119 contoh sintetis khusus tes. Aturan dasar dan aturan cadangan harus mencapai presisi minimal 95%, recall minimal 85%, dan nol kelolosan pada kelompok kritis. Pengujian ini tidak mengukur kelengkapan pencarian, kualitas keputusan Gemini langsung, atau akurasi di lapangan.

Sebelum produksi, amati 25 pemeriksaan dari jam ke-0 sampai jam ke-24 di direktori kerja terpisah. Biarkan proses berjalan. Setiap pemeriksaan menambah satu baris ke `state-observasi/observations.jsonl`. Periksa kegagalan, keterlambatan, perubahan jumlah kartu, permintaan Gemini, dan konsistensi rilis.

```sh
scripts/run-monitor.sh state-observasi _site-observasi --observe
```

Workflow GitHub Actions disiapkan untuk menit ke-17 setiap jam. Jika nanti diaktifkan di repo feed, workflow menyimpan arsip di branch `data` dan menerbitkan direktori hasil melalui GitHub Pages. Branch tersebut mengikuti visibilitas repo. Batasi data yang disimpan dan jangan memasukkan materi uji. Pilih versi website yang mendukung skema 1.2 sebelum mengaktifkan integrasi. Kode lama untuk CLI pengembangan tetap terpisah dari siklus otomatis.

## Batas cakupan

RSS dapat tertunda, hanya berisi sebagian berita, atau mengembalikan URL yang tidak bisa ditelusuri ke artikel asli. Pencocokan lokasi dan penyaringan identitas bersifat konservatif. Artikel valid bisa terlewat. Keberhasilan mengakses kelima sumber tidak menjamin semua kejadian sudah ditemukan.
