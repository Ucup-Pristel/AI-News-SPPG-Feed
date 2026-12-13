# AI-News SPPG Feed

Pemantau berita otomatis untuk dugaan/kejadian keracunan yang berkaitan dengan program Makan Bergizi Gratis (MBG) di **Bandung Raya** (Kota Bandung, Kabupaten Bandung, Kabupaten Bandung Barat, Kota Cimahi, Kabupaten Sumedang). Hasilnya diterbitkan sebagai feed JSON statis di GitHub Pages dan ditampilkan di bagian "Berita terkini" pada [sigma-b.live](https://www.sigma-b.live/) (repo frontend: [nrvaa/tpbw](https://github.com/nrvaa/tpbw)).

Feed publik: `https://ucup-pristel.github.io/AI-News-SPPG-Feed/manifest.json`

## Cara kerja

```text
GitHub Actions (tiap 3 jam)
  -> ambil RSS: Bing News (pencarian lintas media), ANTARA Jabar, detikJabar, Tribun Jabar
  -> normalisasi URL, buang parameter pelacak, gabungkan artikel yang sama dari beberapa sumber
  -> classifier: isu MBG + gangguan kesehatan + lokasi kejadian di Bandung Raya
  -> publikasi otomatis untuk yang lolos aturan ketat; kelompokkan artikel per insiden
  -> rilis immutable releases/<id>/top5.json + manifest.json + status.json
  -> deploy ke GitHub Pages; state disimpan di branch `data`
Website sigma-b.live mengambil manifest saat halaman dibuka (tanpa redeploy website).
```

## Kebijakan publikasi

Publikasi **otomatis penuh, tanpa antrean review** (keputusan proyek Desember 2026). Karena tidak ada manusia di tengah, aturan `relevant` sengaja ketat:

1. Menyebut program (MBG, makan bergizi gratis, SPPG).
2. Menyebut gangguan kesehatan (keracunan, mual, muntah, diare, dirawat, dilarikan ke RS, KLB, dll.).
3. Menyebut lokasi kejadian di Bandung Raya (nama kab/kota atau salah satu dari 106 kecamatan menurut Kepmendagri 2025) dan **tidak** menyebut lokasi di luar Bandung Raya. Lokasi kantor media/dateline ("BANDUNG, KOMPAS.com") tidak dihitung.
4. Bukan berita pencegahan, kebijakan, atau riset tanpa korban.
5. Tautannya menuju artikel, bukan halaman tag, topik, pencarian, atau indeks. URL yang path-nya kosong atau memuat segmen `tag`, `tags`, `topik`, `topic`, `topics`, `label`, `search`, `cari`, `pencarian`, atau `indeks` berstatus `irrelevant`, walaupun judul dan cuplikannya terbaca seperti laporan kejadian.
6. Tidak memuat bantahan eksplisit bahwa kasusnya berasal dari MBG ("bukan akibat MBG", "tidak terkait MBG", "bantah keracunan ... akibat MBG"). Berita seperti itu berstatus `uncertain`.

Yang tidak lolos berstatus `uncertain` (disimpan untuk audit, **tidak pernah** tampil) atau `irrelevant` (tidak disimpan). Contoh yang sengaja ditolak: kasus di Cirebon yang ditulis media berbasis Bandung, berita yang menyebut Bandung Barat dan Pati sekaligus, "Cisarua" tanpa keterangan kabupaten (ada Cisarua di Bogor), berita pencegahan "Cegah keracunan MBG, Pemkot Bandung ...", halaman tag seperti `liputan6.com/tag/keracunan-massal`, dan berita bantahan seperti "Kasus keracunan siswa di Bandung, Mensos: Bukan akibat MBG".

Semua baris yang tersimpan dinilai ulang pada setiap run. Baris yang pernah lolos lalu ditolak aturan yang lebih baru tidak dihapus: persetujuan otomatisnya ditarik (`unreviewed`), kartunya hilang dari rilis berikutnya, dan keputusan beserta alasannya tetap tercatat di branch `data`.

Label status di kartu ditentukan dari kata-kata judul/lede dan tidak pernah lebih tinggi dari "dalam penyelidikan":

| `status` | Arti |
|---|---|
| `reported` | Dilaporkan media |
| `suspected` | Media menyebut dugaan/diduga |
| `under_investigation` | Ada pemeriksaan sampel/lab/penyelidikan |
| `confirmed` | Hanya lewat kurasi manual dari sumber resmi |

Feed hanya memuat judul, nama media, tanggal, lokasi, dan tautan ke artikel asli. Feed tidak menyimpulkan penyebab dan tidak mengaitkan berita dengan titik SPPG tertentu.

### Menyembunyikan berita yang keliru

Edit `config/blocklist.json` di branch `main` (bisa lewat web GitHub), lalu jalankan workflow secara manual atau tunggu run berikutnya:

```json
{"entries": [{"url": "https://media.example/berita-yang-salah", "reason": "lokasi kejadian ternyata di Garut"}]}
```

## Setup sekali di GitHub

1. Merge branch ini ke `main` (jadwal cron hanya berjalan dari branch default).
2. **Settings > Pages > Build and deployment > Source: GitHub Actions.**
3. **Actions > Monitor berita MBG Bandung Raya > Run workflow** untuk run pertama. Run ini membuat branch `data` dan menerbitkan feed.
4. Cek `https://ucup-pristel.github.io/AI-News-SPPG-Feed/` (daftar sederhana) dan `.../status.json` (kesehatan sumber).

GitHub mengirim email bila workflow gagal, termasuk bila semua sumber tidak bisa diakses. Di repo publik, GitHub menonaktifkan workflow terjadwal setelah 60 hari tanpa aktivitas repo; bila ada email pemberitahuan itu, aktifkan lagi lewat tab Actions.

## Kontrak feed

`manifest.json` menunjuk rilis immutable dan menyimpan SHA-256-nya:

```json
{"release": "releases/<id>/top5.json", "sha256": "<sha256 isi rilis>"}
```

Rilis (`schema_version` `1.1`, maksimal 5 insiden terbaru dalam 365 hari, terbaru di atas):

```json
{
  "schema_version": "1.1",
  "generated_at": "ISO-8601",
  "articles": [{
    "title": "Judul dari media",
    "publisher": "Nama media",
    "published": "ISO-8601",
    "url": "https://media/artikel",
    "source_url": "https://media/artikel",
    "image_url": null,
    "status": "suspected",
    "location": "Cipongkor, Kab. Bandung Barat",
    "supporting_sources": [{"url": "...", "publisher": "...", "published": "..."}]
  }]
}
```

Rilis baru hanya dibuat bila isi kartu berubah. Rilis lama tetap dilayani sehingga klien yang menyimpan manifest lama tidak mendapat 404. `status.json` berisi waktu pemeriksaan terakhir dan status tiap sumber.

`audit.json` (dari `monitor --audit-output`) mencatat cara pemeriksaan terakhir membaca setiap item yang menyebut MBG/SPPG atau gangguan kesehatan, apa pun keputusannya, supaya penolakan bisa diaudit. Item yang tidak menyebut keduanya dilewati. Item tanpa tanggal atau di luar jendela 365 hari tidak diklasifikasi, jadi hanya dihitung di `status.json`. Satu artikel bisa muncul lebih dari sekali bila ditemukan beberapa kueri atau sumber, sehingga jumlah `relevant` dan `uncertain` sama dengan `counts` di `status.json`. Keputusan di sini dibaca dari teks yang terlihat pada pemeriksaan itu; kartu publik memakai teks yang tersimpan saat artikel pertama kali ditemukan. `location` terisi bila classifier menemukan lokasi kejadian di Bandung Raya, juga untuk item `uncertain`.

```json
{
  "schema_version": "1.0",
  "checked_at": "ISO-8601",
  "items": [{
    "title": "Judul dari media",
    "url": "https://media/artikel",
    "publisher": "Nama media",
    "published": "ISO-8601",
    "source_id": "bing-news",
    "decision": "uncertain",
    "reasons": ["pencegahan/kebijakan/riset, bukan laporan kejadian"],
    "location": "Kota Bandung"
  }]
}
```

## Pengembangan lokal

Butuh Python 3.12+ dan [uv](https://docs.astral.sh/uv/). Tidak ada dependency runtime di luar standard library.

```sh
uv sync --extra dev
uv run pytest -q
uv run python -m ai_news_sppg doctor --sources config/sources.json --blocklist config/blocklist.json
```

Simulasi satu siklus dari fixture (tanpa jaringan):

```sh
uv run python -m ai_news_sppg backfill --db demo.sqlite3 --offline-fixture tests/fixtures/publisher_rss.xml --source contoh --days 3650
uv run python -m ai_news_sppg publish --db demo.sqlite3 --output site --blocklist config/blocklist.json
uv run python -m ai_news_sppg stage --input site --output _site
python3 -m http.server --directory _site 8000
```

Satu siklus live persis seperti di Actions (butuh internet):

```sh
mkdir -p state && scripts/run-monitor.sh state _site
```

## Perintah CLI

| Perintah | Fungsi |
|---|---|
| `monitor --live` | Ambil semua sumber aktif, klasifikasi, terapkan kebijakan publikasi, tulis `--status-output` |
| `backfill --offline-fixture F` | Sama dengan `monitor`, tetapi dari file RSS/Atom lokal |
| `publish` | Buat rilis immutable + manifest (`--blocklist` dihormati) |
| `stage` | Siapkan direktori GitHub Pages (semua rilis utuh + `index.html`) |
| `state-export` / `state-import` | Simpan/muat state JSON Lines (dipakai branch `data`) |
| `doctor` | Periksa Python, konfigurasi sumber, blocklist, database |
| `curate --file F` | Masukkan metadata kurasi manual (tetap perlu `approve`) |
| `approve ID` / `reject ID` | Review manual |
| `discover --live` | Discovery HTML ANTARA (nonaktif di konfigurasi produksi) |
| `export`, `top5`, `stats`, `sources`, `collect`, `run` | Utilitas lama |

## Batasan

- Classifier berbasis aturan, bukan pemeriksa fakta. Berita yang lokasinya ambigu sengaja dilewatkan, jadi sebagian berita asli bisa tidak tampil.
- Hasil Bing News bisa tidak lengkap atau berubah. Sumber yang gagal dicatat; data lama tidak dihapus.
- Branch `data` bersifat publik dan menyimpan ringkasan maksimal 400 karakter per artikel, bukan isi artikel.
- Gambar hanya diekspor bila berasal dari media RSS penerbit (`enclosure`/`media:*`); thumbnail Bing tidak dipakai.
