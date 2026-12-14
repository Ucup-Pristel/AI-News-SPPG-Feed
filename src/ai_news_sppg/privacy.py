"""Minimize public feed data before storage, audit and optional external processing."""

import re
import unicodedata
from dataclasses import replace
from itertools import chain
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from . import geo, relevance
from .collector import stable_id
from .models import Article

SUMMARY_LIMIT = 400
_TITLE_LIMIT = 260
_WORD = re.compile(r"[^\W_]+")
_MEDIA = frozenset("kompas com detik tempo co antara tribun pikiran rakyat beritasatu cnn indonesia liputan6 "
                   "kabar contoh warta tribunjabar id detikjabar antaranews cnnindonesia".split())

# Shared signals are deliberately case-insensitive: news slugs are often all lowercase.
_PERSONAL = re.compile(
    r"@|\b(?:nik|nisn?|ktp|kk|identitas|nama|bernama|inisial|berinisial|berusia|umur|usia|"
    r"alamat|beralamat|domisili|tinggal|jl|jln|(?<!rawat )jalan|gang|blok|rt|rw|dusun|kampung|kp|"
    r"telepon|telp|ponsel|hp|kontak|nomor|whatsapp|wa|email|lahir|kelas|rekam medis)\b|"
    r"\b\d{1,2}\s*(?:tahun|thn?|bulan)\b|\(\s*\d{1,2}\s*(?:\)|,)|"
    r"\b(?:rt|rw)\d|"
    r"(?:\d[ .()+-]*){10}|\b(?:08|62)\d{7,}", re.I,
)
# Use a small public vocabulary for excerpts instead of trying to enumerate names
# or relying on capitalization. In particular this also drops speakers and credits.
_CONTEXT = """
di ke dari usai pasca setelah sebelum saat ketika akibat karena pada dalam untuk
dengan dan hingga sampai sejak jadi menjadi yang atau akan itu ini ada atas oleh agar jika juga
sebab antara belum bukan tak tidak tanpa salah hanya bahwa berasal bersumber disebabkan diakibatkan
kaitan kaitannya hubungan hubungannya terkait berkaitan berhubungan bantah membantah dibantah bantahan
ternyata melainkan dipastikan memastikan hoaks kabar isu fakta klarifikasi
masih sudah kembali lagi kali pertama baru kedua terakhir hari kemarin besok lalu tahun bulan pekan
pagi siang malam sore pukul wib senin selasa rabu kamis jumat sabtu minggu ahad januari februari maret
april mei juni juli agustus september oktober november desember terjadi tanggal
saat kejadian peristiwa berlangsung menimpa melanda dilaporkan laporan kasus kronologi awal mula
satu dua tiga empat lima enam tujuh delapan sembilan sepuluh sebelas belas puluh ratus ribu lebih kurang
puluhan ratusan ribuan belasan sejumlah seratusan sebanyak sebagian total jumlah jumlahnya mencapai capai
bertambah tambah tembus orang siswa siswi murid pelajar santri guru balita anak warga korban pasien
penerima manfaat ibu hamil peserta didik karyawan pegawai para diantaranya sekolah dasar menengah atas pertama
negeri rakyat sd smp sma smk mi mts tk paud pondok pesantren mengalami alami massal masal keluhkan mengeluh
dirawat perawatan rawat inap jalan pulang dipulangkan membaik sembuh pulih kondisi sehat meninggal dunia
jiwa dibawa dievakuasi rumah rs puskesmas rsud igd rumahsakit fasilitas kesehatan medis mendapat penanganan
ditangani tangani penyebab penyebabnya pemicu picu penyakit pencernaan gangguan muntah mules mulas perut
santap menyantap makan memakan konsumsi mengonsumsi mengkonsumsi minum menu dapur paket nasi lauk ayam
telur susu roti buah kotak basi makanan program gratis penyajian disajikan sesuai sop distribusi disalurkan
kepala pemerintah pemda pemprov kabupaten kota kab kec kecamatan desa kelurahan daerah wilayah jabar jawa
barat dinas kesehatan dinkes kadinkes bgn badan gizi nasional mensos kemensos kementerian menkes kemenkes
bpom polisi polres polda bupati walikota wali gubernur disebut kata sebut soal minta maaf jawab periksa
memeriksa selidiki usut cek diperiksa dicek diuji hasil uji temuan ditemukan bakteri terungkap penyebab
sampel diambil ambil tunggu menunggu keluar evaluasi pengawasan perketat memperketat dihentikan sementara
tutup ditutup operasi hentikan dihentikan buntut imbas penjelasan respons terbaru update berikut
seperti apa begini begitu berita kumpulan kompas news
sdn smpn sman smkn swasta negeri ma warga petugas tua tim staf siswa beberapa ikut terkena para
jan feb mar apr jun jul agu ags sep sept okt nov des bermula jatuh tercatat hingga meningkat
diperbarui diberitakan diterbitkan disampaikan menyampaikan mengatakan ujar menjelaskan menegaskan keterangan
wawancara jumpa pers mengecek meninjau mengunjungi foto ilustrasi
insiden disita ditunggu bikin keluhan sehabis pembagian seusai sesudah dievaluasi dikirim catat telusuri
masuk sepulang mulai mengeluhkan laporkan jemput dibandingkan meluas kirim bantuan ralat memang tetapi selesai
koreksi jajan jajanan inspeksi gelar cara simulasi evakuasi kaji risiko ikuti waspada panduan bila menerima
tetapkan pernah lakukan hal serupa setahun tragedi kantongi terus berulang desakan menghentikan menguat
komisi dpr satgas dibentuk aturan keamanan pangan prasmanan diproses hukum tiap sistem
tegas pastikan membenarkan menepis ditepis menyangkal sangkal meralat pencabutan mencabut dicabut dugaan
bantahan memastikan dikaitkan menolak tudingan berhubungan menyangkal sama sekali nihil negatif positif
ditemukan takkan mustahil hoax disinformasi kabar palsu penyangkalan kabar beredar
tersebut sumber memicu sebabkan menyebabkan membuat tepis adanya terbukti bebas bohong benar resmi
apakah mungkin apabila berpotensi olahan dapat bisa sempat dinyatakan tanggapan dapur penyedia diduga
persib menang kandang lanjutan detail read id nasional artikel jabar berita daerah regional peristiwa
pemkab pemkot kodya cekungan raya kec barat timur utara selatan tengah
"""


def _words(text):
    return set(_WORD.findall(text.casefold()))


_CONTEXT_WORDS = _words(_CONTEXT) | _MEDIA
for _phrases in (relevance.PROGRAM, relevance.ILLNESS, relevance.INVESTIGATION, relevance.SUSPECTED,
                 relevance.NON_INCIDENT, relevance.REJECT):
    _CONTEXT_WORDS.update(_words(" ".join(_phrases)))
# A place such as "Tanjung Sari" is public context. "Sari" alone can be a child's name.
_PLACES = {name.casefold() for name in chain(*geo.REGION_ALIASES.values(), *geo.DISTRICTS.values(),
                                             *geo.DISTRICT_VARIANTS.values(), geo.OUT_AREAS,
                                             set(geo.OUT_REGIONS) - geo.PREFIX_ONLY)}
_CONTEXT_WORDS.update(_PLACES)
_COMPOSITE = "|".join(sorted((re.escape(p) for p in _PLACES if " " in p), key=len, reverse=True))
_TOKEN = re.compile(r"\b(?:" + _COMPOSITE + r")\b|" + _WORD.pattern, re.I)


def _sensitive(text):
    return _PERSONAL.search(re.sub(r"[-_/–—]+", " ", unicodedata.normalize("NFKC", text)))


def _unknown(text):
    return [word for word in _TOKEN.findall(text) if not word.isdecimal() and word.casefold() not in _CONTEXT_WORDS]


def _url(raw):
    if not raw or len(raw) > 2048 or re.search(r"[\s\\]", raw):
        return None
    try:
        parts = urlsplit(raw)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
            return None
        path = unquote(parts.path, errors="strict")
        if re.search(r"[\x00-\x1f%\\]", path) or _sensitive(parts.hostname):
            return None
        for slug in path.split("/"):
            # Numeric segments on publisher routes often encode issue dates or article IDs.
            if parts.hostname.split(".")[-2:] == ["cnnindonesia", "com"] and re.fullmatch(r"20\d{12}-\d{1,4}-\d{1,9}", slug):
                continue
            if _sensitive(slug):
                return None
            unknown = _unknown(re.sub(r"[-_]+", " ", slug))
            if len(unknown) >= 2 or (unknown and re.search(
                    r"\b(?:siswa|siswi|murid|anak|pelajar|korban|pasien|santri|keracunan|sakit|meninggal|mbg|sppg)\b",
                    slug.replace("_", "-"), re.I)):
                return None
        # Retain only numeric article identifiers, never tracking data or free-form queries.
        query = urlencode([(k, v) for k, v in parse_qsl(parts.query)
                           if k in ("p", "id") and re.fullmatch("[1-9][0-9]{0,8}", v)])
        return parts._replace(query=query, fragment="").geturl()
    except ValueError:
        return None


def _excerpt(text):
    text = " ".join((text or "").split())[:SUMMARY_LIMIT]
    # Strip datelines first: masking a publisher must not turn its city into an incident location.
    _, text = geo.split_dateline(text)
    sensitive = _sensitive(text) or re.search(r"\d{5,}|https?://", text, re.I)
    if sensitive:
        # Discard contacts and numbers, retaining topic words if present. A denial in
        # a lede containing personal details must still be able to veto a headline.
        text = re.sub(r"https?://\S+|\S*@\S+|\d+", "…", text, flags=re.I)
        if not any(term in text.casefold() for term in relevance.PROGRAM + relevance.ILLNESS):
            return ""

    def public(match):
        word = match.group()
        return word if word.isdecimal() or word.casefold() in _CONTEXT_WORDS else "…"

    return re.sub(r"…(?: +…)+", "…", _TOKEN.sub(public, text))


def safe_article(article: Article) -> Article | None:
    """Never rewrite an unsafe headline/slug into a different public article."""
    title = " ".join((article.title or "").split())
    url = _url(article.url)
    if not url or not title or len(title) > _TITLE_LIMIT or _sensitive(title) or re.search(r"\d{5,}", title):
        return None
    if _unknown(title) or re.search(r"[<>\x00-\x1f]", title):
        return None
    publisher = article.publisher or ""
    if _sensitive(publisher) or len(publisher) > 90 or _words(publisher) - _CONTEXT_WORDS:
        publisher = ""
    return replace(article, title=title, url=url, summary=_excerpt(article.summary),
                   publisher=publisher, stable_id=stable_id(url), image_url=None, image_provenance=None)
