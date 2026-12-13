"""Deterministic screening for reported MBG poisoning incidents in Bandung Raya.

Publication is automatic, so ``relevant`` is deliberately strict: the item must name the
MBG programme, a health problem, and an incident location inside Bandung Raya with no
place outside it. Anything short of that is ``uncertain`` and is never published. A link to
a tag or index page is not an article, and a text that says the case did not come from MBG
is not a report of an MBG incident.
"""

import re
from urllib.parse import urlsplit

from .geo import locate, normalize, split_dateline
from .models import Article, Result

PROGRAM = ("mbg", "makan bergizi gratis", "makanan bergizi gratis", "makan bergizi", "sppg",
           "satuan pelayanan pemenuhan gizi", "makan siang gratis", "program makan gratis")
ILLNESS = ("keracunan", "muntaber", "diare", "muntah", "mual", "pusing", "sakit perut", "sakit kepala", "gejala",
           "kejadian luar biasa", "klb", "pingsan", "dirawat", "dilarikan", "dirujuk", "opname", "sakit")
# Prevention, policy or research coverage that mentions poisoning without reporting an incident.
NON_INCIDENT = ("cegah", "mencegah", "pencegahan", "antisipasi", "mengantisipasi", "preventif", "sosialisasi",
                "edukasi", "pelatihan", "bimtek", "penelitian", "peneliti", "riset", "kajian", "studi", "webinar",
                "seminar", "tips", "uji coba", "sertifikasi", "slhs")
REJECT = ("pengadaan", "procurement", "anggaran", "rekrut", "pemasok", "supplier", "kebijakan", "persib",
          "sepak bola", "pertanian", "benih", "pajak", "edukasi", "sosialisasi", "preventif")
_VICTIM = (r"(?:siswa|murid|pelajar|santri|guru|balita|anak|orang|warga|korban|penerima manfaat|ibu hamil|"
           r"peserta didik|karyawan|pegawai)")
_COUNT = (r"(?:\d[\d.,]*|puluhan|ratusan|ribuan|belasan|sejumlah|seratusan|dua|tiga|empat|lima|enam|tujuh|"
          r"delapan|sembilan|sepuluh|sebelas)")
STRONG_INCIDENT = tuple(re.compile(p) for p in (
    rf"\b{_COUNT}\s+{_VICTIM}\b", r"\bkorban\b", r"\bdilarikan\b", r"\bdirawat\b", r"\bdirujuk\b",
    r"\bdievakuasi\b", r"\bopname\b", r"\bpingsan\b", r"\bmeninggal\b", r"\bklb\b", r"\bkejadian luar biasa\b",
    r"\b(?:diduga|dugaan|alami|mengalami|terjadi)\s+keracunan\b", r"\bkeracunan massal\b",
    r"\b(?:usai|setelah|seusai|sesudah)\s+(?:makan|menyantap|santap|mengonsumsi|konsumsi|minum|memakan)\b",
    r"\b(?:puskesmas|rsud|igd|rumahsakit)\b",
))
INVESTIGATION = ("sampel", "uji lab", "laboratorium", "labkesda", "diselidiki", "penyelidikan", "investigasi",
                 "diperiksa", "pemeriksaan", "olah tkp", "bpom", "hasil lab")
SUSPECTED = ("diduga", "dugaan", "suspek", "terindikasi", "disinyalir")
# Reason for items that name neither the programme nor a health problem; the audit file leaves them out.
OFF_TOPIC = "bukan isu MBG atau gangguan kesehatan"

# A search feed also returns listings ("https://www.liputan6.com/tag/keracunan-massal") whose title and snippet
# read like a report. A listing is any URL with one of these path segments, or with no path at all.
INDEX_PAGE = "halaman tag/indeks, bukan artikel"
INDEX_SEGMENTS = frozenset({"tag", "tags", "topik", "topic", "topics", "label", "search", "cari", "pencarian", "indeks"})

# An explicit statement that the case did not come from the programme ("Mensos: Bukan akibat MBG").
DENIAL = "ada bantahan: kasus disebut bukan dari MBG"
_DENIED = ("mbg", "makan bergizi gratis", "makanan bergizi gratis", "makan bergizi", "sppg",
           "satuan pelayanan pemenuhan gizi")
_LINK = ("ada", "berasal", "bersumber", "disebabkan", "diakibatkan", "kaitan", "kaitannya", "hubungan", "hubungannya",
         "terkait", "berkaitan", "berhubungan", "akibat", "karena", "dari", "oleh", "dengan")
_FILLER = ("program", "makanan", "menu", "dapur", "paket", "konsumsi", "mengonsumsi", "menyantap", "santap", "penerima")
_CAUSE = ("akibat", "karena", "dari", "berasal dari", "bersumber dari", "disebabkan", "disebabkan oleh", "diakibatkan")


def _any(phrases):
    return "(?:" + "|".join(sorted(map(re.escape, phrases), key=len, reverse=True)) + ")"


# Matched on normalized text, where words are separated by exactly one space.
_PROGRAMME = rf"(?: {_any(_FILLER)}){{0,2}} {_any(_DENIED)}(?![a-z0-9])"
DENIALS = tuple(re.compile(r"(?<![a-z0-9])" + p + _PROGRAMME) for p in (
    rf"bukan(?: {_any(_LINK)}){{0,4}}",                      # "bukan akibat MBG", "bukan penerima MBG", "bukan MBG"
    rf"(?:tidak|tak)(?: {_any(_LINK)}){{1,4}}",              # "tidak terkait MBG", "tak ada kaitannya dengan program MBG"
    rf"(?:membantah|dibantah|bantahan|bantah)(?: \S+){{0,4}} {_any(_CAUSE)}",   # "bantah keracunan ... akibat MBG"
))


def _clean(value):
    return re.sub(r"\s+", " ", value or "").strip()


def _hits(words, text):
    return [w for w in words if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text)]


def incident_status(text):
    """Conservative status from wording. Never returns ``confirmed``; that needs an official source and a human."""
    norm = normalize(text)
    if _hits(INVESTIGATION, norm):
        return "under_investigation"
    if _hits(SUSPECTED, norm):
        return "suspected"
    return "reported"


def is_index_page(url: str) -> bool:
    """True for a tag, topic, search or index listing and for a site's front page. No URL at all is not one."""
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        path = urlsplit(raw).path
    except ValueError:
        return False
    segments = [segment for segment in path.lower().split("/") if segment]
    return not segments or not INDEX_SEGMENTS.isdisjoint(segments)


def denies_programme(text: str) -> bool:
    """True when the text says outright that the case did not come from the programme."""
    norm = normalize(text)
    return any(pattern.search(norm) for pattern in DENIALS)


def _where(article: Article):
    title = _clean(article.title)
    dateline, body = split_dateline(_clean(article.summary))
    return title, body, locate(title, body, dateline)


def location_label(article: Article) -> str | None:
    """Label of the incident location as the classifier reads it, whatever the decision."""
    return _where(article)[2].label


def classify(article: Article) -> Result:
    title, body, where = _where(article)
    text = normalize(f"{title} {body}")
    # "rumah sakit" names a hospital, not an illness; keep it as one token.
    text = text.replace("rumah sakit", "rumahsakit")
    program, illness = _hits(PROGRAM, text), _hits(ILLNESS, text)
    evidence = tuple(program + illness + list(where.names))

    def result(decision, *reasons):
        if decision != "relevant":
            return Result(article, decision, evidence, reasons=reasons)
        return Result(article, decision, evidence, where.region, where.district, where.label,
                      incident_status(f"{title} {body}"), reasons)

    if not program and not illness:
        return result("irrelevant", OFF_TOPIC)
    if is_index_page(article.url):
        return result("irrelevant", INDEX_PAGE)
    if where.status == "out":
        return result("irrelevant", "lokasi di luar Bandung Raya: " + ", ".join(where.outside))
    if _hits(REJECT, text) and not illness:
        return result("irrelevant", "topik MBG non-insiden")
    if not program:
        return result("uncertain", "tidak menyebut MBG/SPPG")
    if not illness:
        return result("uncertain", "tidak ada indikasi gangguan kesehatan")
    strong = any(p.search(text) for p in STRONG_INCIDENT)
    if _hits(NON_INCIDENT, text) and not strong:
        return result("uncertain", "pencegahan/kebijakan/riset, bukan laporan kejadian")
    if where.status == "mixed":
        return result("uncertain", "lokasi campuran: " + ", ".join(where.outside))
    if where.status == "ambiguous":
        return result("uncertain", "nama kecamatan ambigu tanpa wilayah pendukung")
    if where.status == "dateline":
        return result("uncertain", "lokasi hanya dari dateline")
    if where.status != "in":
        return result("uncertain", "lokasi kejadian tidak disebut")
    # Last, so that it only ever turns a would-be ``relevant`` into ``uncertain``. ``text`` is the title and the lede
    # as screened above, so "rumah sakit" counts as one word here.
    if denies_programme(text):
        return result("uncertain", DENIAL)
    return result("relevant", "MBG + gangguan kesehatan + lokasi Bandung Raya")
