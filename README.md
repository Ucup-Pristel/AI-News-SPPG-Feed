# State monitor AI-News SPPG

Branch ini ditulis otomatis oleh workflow `Monitor berita MBG Bandung Raya`. Jangan diedit manual.

- `articles.jsonl`: satu artikel per baris (metadata, ringkasan pendek, hasil klasifikasi, status review).
- `site/`: rilis feed immutable (`releases/<id>/top5.json`) dan `manifest.json` yang dilayani GitHub Pages.

Untuk menyembunyikan artikel dari feed publik, tambahkan URL atau id-nya ke `config/blocklist.json` di branch `main`.
