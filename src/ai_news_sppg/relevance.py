"""Deterministic screening for reported MBG poisoning incidents in Bandung Raya.

Publication is automatic, so ``relevant`` is deliberately strict: the item must name the
MBG programme, a health problem, and an incident location inside Bandung Raya with no
place outside it. Anything short of that is ``uncertain`` and is never published. A link to
a tag or index page is not an article, and a text that says the case did not come from MBG
is not a report of an MBG incident.
"""

import re
from urllib.parse import unquote, urlsplit

from .geo import DISTRICT_VARIANTS, REGION_ALIASES, locate, normalize, split_dateline
from .models import Article, Result

PROGRAM = ("mbg", "makan bergizi gratis", "makanan bergizi gratis", "makan bergizi", "sppg",
           "satuan pelayanan pemenuhan gizi", "makan siang gratis", "program makan gratis")
ILLNESS = ("keracunan", "muntaber", "mulas", "mules", "masuk rumahsakit", "diare", "muntah", "mual", "pusing", "sakit perut", "sakit kepala", "gejala",
           "kejadian luar biasa", "klb", "pingsan", "dirawat", "dilarikan", "dirujuk", "opname", "sakit")
# Prevention, policy or research coverage that mentions poisoning without reporting an incident.
NON_INCIDENT = ("cegah", "mencegah", "pencegahan", "antisipasi", "mengantisipasi", "preventif", "sosialisasi",
                "edukasi", "pelatihan", "bimtek", "penelitian", "peneliti", "riset", "kajian", "studi", "webinar",
                "seminar", "tips", "uji coba", "sertifikasi", "slhs", "simulasi", "latihan", "penyuluhan",
                "mitigasi", "waspadai", "antisipatif", "rekomendasi", "potensi", "risiko", "resiko",
                "rawan", "agar tidak", "hindari", "menghindari", "waspada", "panduan", "cara mengatasi",
                "protokol", "kesiapsiagaan", "peringatan", "wacana", "sepanjang tahun", "setahun tragedi",
                "jika", "apabila", "berpotensi", "dikhawatirkan", "ilustrasi", "imbauan", "mengimbau")
REJECT = ("pengadaan", "procurement", "anggaran", "rekrut", "pemasok", "supplier", "kebijakan", "persib",
          "sepak bola", "pertanian", "benih", "pajak", "edukasi", "sosialisasi", "preventif")
_VICTIM = (r"(?:siswa|siswi|murid|pelajar|santri|guru|balita|anak|orang(?! tua)|warga|korban|pasien|penerima manfaat|ibu hamil|"
           r"peserta didik|karyawan|pegawai)")
INVESTIGATION = ("sampel", "uji lab", "laboratorium", "labkesda", "diselidiki", "penyelidikan", "investigasi",
                 "diperiksa", "pemeriksaan", "olah tkp", "bpom", "hasil lab")
SUSPECTED = ("diduga", "dugaan", "suspek", "terindikasi", "disinyalir")
# Reason for items that name neither the programme nor a health problem; the audit file leaves them out.
OFF_TOPIC = "bukan isu MBG atau gangguan kesehatan"

# A search feed also returns listings ("https://www.liputan6.com/tag/keracunan-massal") whose title and snippet
# read like a report. A listing is any URL with one of these path segments, or with no path at all.
INDEX_PAGE = "halaman tag/indeks, bukan artikel"
INDEX_SEGMENTS = frozenset({"tag", "tags", "topik", "topic", "topics", "label", "search", "cari", "pencarian", "indeks",
                            "index", "index.html", "arsip", "archive", "category", "kategori", "kanal", "author",
                            "feed", "rss", "redirect", "login", "profil", "foto", "video", "galeri"})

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


_HEALTH = _any(tuple(w for w in ILLNESS if w not in ("gejala", "klb", "kejadian luar biasa")))
_PROGRAM = _any(PROGRAM)
# Distinguish an explicit correction of causation from weaker claims that
# still make the original report unsafe to publish.
_REVERSE_DENIAL = re.compile(
    rf"\b{_PROGRAM} (?:itu |tersebut )?(?:bukan(?:lah)? (?:penyebab(?:nya)?|pemicu|sumber)|"
    rf"(?:tidak|tak) (?:menyebabkan|memicu|terkait|berkaitan|ada kaitan|ada hubungan))\b"
)
_NO_CAUSE = re.compile(
    rf"\b(?:bukan(?:lah)? (?:akibat|karena|dari|berasal dari|bersumber dari|disebabkan(?: oleh)?|diakibatkan(?: oleh)?)|"
    rf"(?:tidak|tak) (?:ada (?:kaitan|hubungan)(?:nya)?|terkait|berkaitan|berhubungan|disebabkan|diakibatkan|"
    rf"berasal|bersumber)(?: dengan| dari| oleh)?)(?: makanan dari)?{_PROGRAMME}"
)
_REBUTTAL = re.compile(
    rf"\b(?:bantah|membantah|dibantah|menepis|ditepis|tepis|menyangkal|disangkal|sangkal)"
    rf"(?: \w+){{0,4}} keracunan(?: \w+){{0,3}} {_PROGRAM}\b"
)
# An active verb with another object ("SPPG bantah menu basi") does
# not refute the incident. A standalone rebuttal or a passive verb can.
_POST_REBUTTAL = re.compile(
    r"\b(?:dibantah|ditepis|disangkal)\b|"
    r"\b(?:bantah|membantah|menepis|tepis|menyangkal|sangkal)(?: (?:kabar|isu|hal|laporan) (?:itu|tersebut))?$"
)
_UNPROVEN = re.compile(r"\b(?:belum|tidak|tak) (?:(?:bisa|dapat) )?(?:terbukti|dibuktikan|dipastikan)\b")
_DENIED_EVENT = re.compile(
    r"\b(?:(?:tidak|tak) (?:(?:pernah )?(?:mengalami|alami|ada|terjadi) )?|nihil )"
    r"(?:kasus |korban )?keracunan\b"
)
_NO_EVENT = re.compile(
    r"\b(?:(?:tidak|tak|belum) (?:pernah )?(?:ada|terjadi|ditemukan|terbukti|mengalami|alami|terbukti menyebabkan)"
    r"(?! korban jiwa)(?: \w+){0,4} (?:keracunan|mual|muntah|sakit|diare)|nihil (?:kasus |korban )?keracunan|"
    r"bukan (?:usai|seusai|sesudah|setelah|sehabis)|bebas (?:dari )?keracunan|hoaks|hoax|kabar bohong|"
    r"tidak benar|(?:tidak|tak) keracunan|(?:tidak|tak) (?:mual|muntah|diare|sakit)(?: perut)? "
    r"(?:usai|seusai|setelah|sesudah|karena|akibat)|bukan (?:kasus )?keracunan"
    r"(?! (?:mbg|sppg) (?:pertama|terakhir))|(?:tidak|tak|belum) terbukti (?:akibat|dari|karena|terkait))\b"
)
_ATTRIBUTION = re.compile(
    r"\b(?:dinkes|kadinkes|dinas kesehatan|kemenkes|bgn|badan gizi nasional|bpom|mensos|kemensos|"
    r"polisi|polres|pemkot|pemkab|hasil (?:lab|laboratorium|uji lab|penyelidikan)|klarifikasi resmi|koreksi|ralat)\b"
)
# Require a programme/illness link within a single clause, or consumption
# of a programme meal in the same sentence as the reported symptoms.
_MEAL = (rf"(?:usai|setelah|seusai|sesudah|sehabis|akibat|karena|dari|pasca|diduga akibat|diduga dari)"
         rf"(?: (?:makan|menyantap|santap|mengonsumsi|mengkonsumsi|konsumsi|minum|memakan|menu|makanan|"
         rf"paket|program|nasi|kotak|dari|dapur|olahan|pembagian|distribusi)){{0,5}} {_PROGRAM}")
_LINKED = re.compile(
    rf"\b(?:keracunan(?: massal)?(?: menu| makanan| program| paket)? {_PROGRAM}|"
    rf"{_PROGRAM}(?: diduga)?(?: memicu| picu| sebabkan| menyebabkan| bikin)? keracunan|"
    rf"{_PROGRAM}(?: diduga)? (?:bikin|membuat|sebabkan|menyebabkan) {_VICTIM} {_HEALTH}|"
    rf"(?:sampel|menu) {_PROGRAM} (?:setelah|usai) {_VICTIM}(?: {_VICTIM})? {_HEALTH}|"
    rf"{_HEALTH} (?:para )?penerima {_PROGRAM}|penerima {_PROGRAM} {_HEALTH}|"
    rf"(?:{_HEALTH}|klb)(?: \w+){{0,10}} {_MEAL}|{_MEAL}(?: \w+){{0,10}} {_HEALTH})\b"
)


def _sentences(*parts, separate_subjects=False):
    for part in parts:
        norm = normalize(part).replace("rumah sakit", "rumahsakit")
        norm = re.sub(r"\b(kab|kec)\.", r"\1", norm)
        if separate_subjects:
            # Keep an introductory meal phrase ("Usai makan MBG, siswa ...")
            # attached, but don't borrow the meal from a new subject's clause.
            norm = re.sub(rf",\s+(?=(?:{_VICTIM}|petugas|dinkes|polisi|sekolah)\b(?!\s*:))",
                          lambda m: m.group() if re.search(rf"{_MEAL}$", norm[:m.start()]) else "; ", norm)
        for sentence in re.split(r"[.!?;]|\b(?:sedangkan|sementara itu|namun|tetapi|padahal)\b", norm):
            words = re.sub(r"[^a-z0-9]+", " ", sentence).strip()
            if words:
                yield words


def _denied_report(sentence):
    link = _LINKED.search(sentence)
    if not link:
        return False
    return bool(_POST_REBUTTAL.search(sentence, link.end()) or
                any(link.start() < denial.end() <= link.end() for denial in _DENIED_EVENT.finditer(sentence)))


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
        parsed = urlsplit(raw)
        if parsed.hostname in ("news.google.com", "bing.com", "www.bing.com"):
            return True
        path = unquote(parsed.path)
    except ValueError:
        return False
    segments = [segment for segment in path.lower().split("/") if segment]
    return not segments or not INDEX_SEGMENTS.isdisjoint(segments)


def denies_programme(text: str) -> bool:
    """Withhold disputed or unsubstantiated reports, even without a definitive correction."""
    norm = normalize(text)
    return (any(p.search(norm) for p in (*DENIALS, _REVERSE_DENIAL, _NO_CAUSE, _REBUTTAL, _NO_EVENT, _UNPROVEN))
            or any(_denied_report(sentence) for sentence in _sentences(norm)))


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
    if _hits(NON_INCIDENT + REJECT, text):
        return result("uncertain", "pencegahan/kebijakan/riset, bukan laporan kejadian")
    if where.status == "mixed":
        return result("uncertain", "lokasi campuran: " + ", ".join(where.outside or where.names))
    if where.status == "ambiguous":
        return result("uncertain", "nama kecamatan ambigu tanpa wilayah pendukung")
    if where.status == "dateline":
        return result("uncertain", "lokasi hanya dari dateline")
    if where.status != "in":
        return result("uncertain", "lokasi kejadian tidak disebut")
    if denies_programme(f"{title}. {body}"):
        return result("uncertain", DENIAL)
    if ("?" in title or not re.search(rf"\b{_HEALTH}\b", text)
            or not any(_LINKED.search(s) for s in _sentences(title, body, separate_subjects=True))):
        return result("uncertain", "kaitan gangguan kesehatan dengan MBG tidak jelas")
    return result("relevant", "MBG + gangguan kesehatan + lokasi Bandung Raya")


def is_correction(article: Article) -> bool:
    """Only a clear, attributed local correction can supersede another report."""
    title, body, where = _where(article)
    if where.status != "in" or is_index_page(article.url) or "?" in title + body:
        return False
    text = normalize(f"{title} {body}")
    if not re.search(rf"\b{_HEALTH}\b", text) or _hits(NON_INCIDENT, text):
        return False
    for clause in _sentences(title, body):
        if (not _ATTRIBUTION.search(clause) or _UNPROVEN.search(clause)
                or _hits(("belum", "apakah", "mungkin", "diduga", "bisa jadi", "tidak membantah"), clause)):
            continue
        if _denied_report(clause) or any(p.search(clause) for p in (_NO_CAUSE, _REVERSE_DENIAL, _REBUTTAL)):
            return True
    return False


_AFFECTED = re.compile(rf"\b{_VICTIM}\b")
_SYMPTOM = re.compile(rf"\b{_HEALTH}\b")
_EVENT = re.compile(r"\b(?:insiden|kejadian|peristiwa|kasus|terjadi|klb)\b")


def _site_pattern(names):
    # Use the gazetteer's resolved names so that e.g. "di Kecamatan Pacet"
    # can be corroborated by a regency elsewhere in the lede. An authority's
    # name or a referral hospital by itself is not an incident site.
    aliases = set()
    for name in names:
        aliases.add(name.lower())
        aliases.update(DISTRICT_VARIANTS.get(name, ()))
        aliases.update(REGION_ALIASES.get(name, ()))
    return re.compile(
        rf"(?:^|\b(?:di|kecamatan|kec|sekolah|{_VICTIM}|{_PROGRAM}|keracunan) )"
        rf"{_any(aliases)}\b"
    )


def strict_fallback(article: Article) -> bool:
    """Require a linked illness plus local incident and victim evidence in the same RSS item."""
    if classify(article).decision != "relevant":
        return False
    title, body, where = _where(article)
    site = _site_pattern(where.names)
    victims = local = False
    for sentence in _sentences(title, body):
        if _hits(("jika", "apabila", "mungkin", "isu", "berpotensi"), sentence):
            return False
        affected = _AFFECTED.search(sentence)
        symptoms = _SYMPTOM.search(sentence)
        if (symptoms and affected) or _hits(("korban", "pasien"), sentence):
            victims = True
        transport = affected and _hits(("dibawa", "dievakuasi", "ditangani"), sentence)
        if (symptoms or _EVENT.search(sentence) or transport) and site.search(sentence):
            local = True
    return victims and local
