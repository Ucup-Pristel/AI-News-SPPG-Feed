"""Gazetteer for deciding whether a reported incident happened in Bandung Raya.

Kecamatan names follow Kepmendagri No 300.2.2-2138 Tahun 2025 (via the MIT-licensed
cahyadsn/wilayah dataset). Out-of-area names cover every other kabupaten/kota in
Indonesia plus province names and their common abbreviations.

The location of the incident decides relevance, not the publisher's office. A news
item is in scope only when its title or lede names a place inside Bandung Raya and
names no place outside it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

KBB = "Kabupaten Bandung Barat"
KAB_BANDUNG = "Kabupaten Bandung"
KOTA_BANDUNG = "Kota Bandung"
CIMAHI = "Kota Cimahi"
SUMEDANG = "Kabupaten Sumedang"
BANDUNG_GENERIC = "Bandung"

REGION_ALIASES = {
    KBB: ("kabupaten bandung barat", "kab. bandung barat", "kab bandung barat", "pemkab bandung barat",
          "pemda kbb", "bandung barat", "kbb"),
    KAB_BANDUNG: ("kabupaten bandung", "kab. bandung", "kab bandung", "pemkab bandung"),
    KOTA_BANDUNG: ("kota bandung", "pemkot bandung", "kodya bandung"),
    CIMAHI: ("kota cimahi", "pemkot cimahi", "cimahi"),
    SUMEDANG: ("kabupaten sumedang", "kab. sumedang", "kab sumedang", "pemkab sumedang", "sumedang"),
    BANDUNG_GENERIC: ("bandung raya", "cekungan bandung", "bandung"),
}

DISTRICTS = {
    KAB_BANDUNG: ("Arjasari", "Baleendah", "Banjaran", "Bojongsoang", "Cangkuang", "Cicalengka", "Cikancung",
                  "Cilengkrang", "Cileunyi", "Cimaung", "Cimenyan", "Ciparay", "Ciwidey", "Dayeuhkolot", "Ibun",
                  "Katapang", "Kertasari", "Kutawaringin", "Majalaya", "Margaasih", "Margahayu", "Nagreg", "Pacet",
                  "Pameungpeuk", "Pangalengan", "Paseh", "Pasirjambu", "Rancabali", "Rancaekek", "Solokanjeruk",
                  "Soreang"),
    SUMEDANG: ("Buahdua", "Cibugel", "Cimalaka", "Cimanggung", "Cisarua", "Cisitu", "Conggeang", "Darmaraja",
               "Ganeas", "Jatigede", "Jatinangor", "Jatinunggal", "Pamulihan", "Paseh", "Rancakalong", "Situraja",
               "Sukasari", "Sumedang Selatan", "Sumedang Utara", "Surian", "Tanjungkerta", "Tanjungmedar",
               "Tanjungsari", "Tomo", "Ujungjaya", "Wado"),
    KBB: ("Batujajar", "Cihampelas", "Cikalongwetan", "Cililin", "Cipatat", "Cipeundeuy", "Cipongkor", "Cisarua",
          "Gununghalu", "Lembang", "Ngamprah", "Padalarang", "Parongpong", "Rongga", "Saguling", "Sindangkerta"),
    KOTA_BANDUNG: ("Andir", "Antapani", "Arcamanik", "Astanaanyar", "Babakan Ciparay", "Bandung Kidul",
                   "Bandung Kulon", "Bandung Wetan", "Batununggal", "Bojongloa Kaler", "Bojongloa Kidul",
                   "Buahbatu", "Cibeunying Kaler", "Cibeunying Kidul", "Cibiru", "Cicendo", "Cidadap", "Cinambo",
                   "Coblong", "Gedebage", "Kiaracondong", "Lengkong", "Mandalajati", "Panyileukan", "Rancasari",
                   "Regol", "Sukajadi", "Sukasari", "Sumur Bandung", "Ujungberung"),
    CIMAHI: ("Cimahi Selatan", "Cimahi Tengah", "Cimahi Utara"),
}

# Kecamatan that share a name with a kecamatan outside Bandung Raya (same Kepmendagri data).
# They count only when another, unambiguous Bandung Raya place is named too.
AMBIGUOUS_DISTRICTS = {
    "Banjaran": "Kabupaten Majalengka", "Pameungpeuk": "Kabupaten Garut",
    "Pacet": "Kabupaten Cianjur, Kabupaten Mojokerto", "Majalaya": "Kabupaten Karawang",
    "Tanjungsari": "Kabupaten Bogor, Gunungkidul, Lampung Selatan", "Sukasari": "Kabupaten Subang, Purwakarta",
    "Pamulihan": "Kabupaten Garut", "Cisarua": "Kabupaten Bogor", "Cipeundeuy": "Kabupaten Subang",
    "Sukajadi": "Kota Pekanbaru", "Cidadap": "Kabupaten Sukabumi", "Lengkong": "Kabupaten Sukabumi, Nganjuk",
}
# Soreang (Parepare) and Lembang (Pinrang) also have namesakes, but both are in South Sulawesi;
# a story about them would name Parepare, Pinrang or Sulawesi, which the out-of-area list catches.

DISTRICT_VARIANTS = {
    "Ujungberung": ("ujung berung",), "Buahbatu": ("buah batu",), "Astanaanyar": ("astana anyar",),
    "Kiaracondong": ("kiara condong",), "Cikalongwetan": ("cikalong wetan",), "Gununghalu": ("gunung halu",),
    "Solokanjeruk": ("solokan jeruk",), "Dayeuhkolot": ("dayeuh kolot",), "Bojongsoang": ("bojong soang",),
    "Margaasih": ("marga asih",), "Kutawaringin": ("kuta waringin",), "Baleendah": ("bale endah",),
    "Pasirjambu": ("pasir jambu",), "Tanjungsari": ("tanjung sari",), "Tanjungkerta": ("tanjung kerta",),
    "Tanjungmedar": ("tanjung medar",), "Rancakalong": ("ranca kalong",), "Jatinunggal": ("jati nunggal",),
    "Jatigede": ("jati gede",), "Ujungjaya": ("ujung jaya",), "Buahdua": ("buah dua",),
    "Mandalajati": ("mandala jati",), "Batununggal": ("batu nunggal",), "Rancasari": ("ranca sari",),
    "Rancaekek": ("ranca ekek",), "Rancabali": ("ranca bali",), "Sindangkerta": ("sindang kerta",),
    "Batujajar": ("batu jajar",), "Padalarang": ("kota baru parahyangan",),
}

# Every kabupaten/kota outside Bandung Raya (Kepmendagri 2025), without the Kabupaten/Kota prefix.
OUT_REGIONS = (
    "Aceh Barat", "Aceh Barat Daya", "Aceh Besar", "Aceh Jaya", "Aceh Selatan", "Aceh Singkil", "Aceh Tamiang",
    "Aceh Tengah", "Aceh Tenggara", "Aceh Timur", "Aceh Utara", "Agam", "Alor", "Ambon", "Asahan", "Asmat",
    "Badung", "Balangan", "Balikpapan", "Banda Aceh", "Bandar Lampung", "Banggai", "Banggai Kepulauan",
    "Banggai Laut", "Bangka", "Bangka Barat", "Bangka Selatan", "Bangka Tengah", "Bangkalan", "Bangli", "Banjar",
    "Banjarbaru", "Banjarmasin", "Banjarnegara", "Bantaeng", "Bantul", "Banyuasin", "Banyumas", "Banyuwangi",
    "Barito Kuala", "Barito Selatan", "Barito Timur", "Barito Utara", "Barru", "Batam", "Batang", "Batanghari",
    "Batu", "Batu Bara", "Bau Bau", "Bekasi", "Belitung", "Belitung Timur", "Belu", "Bener Meriah", "Bengkalis",
    "Bengkayang", "Bengkulu", "Bengkulu Selatan", "Bengkulu Tengah", "Bengkulu Utara", "Berau", "Biak Numfor",
    "Bima", "Binjai", "Bintan", "Bireuen", "Bitung", "Blitar", "Blora", "Boalemo", "Bogor", "Bojonegoro",
    "Bolaang Mongondow", "Bolaang Mongondow Selatan", "Bolaang Mongondow Timur", "Bolaang Mongondow Utara",
    "Bombana", "Bondowoso", "Bone", "Bone Bolango", "Bontang", "Boven Digoel", "Boyolali", "Brebes", "Bukittinggi",
    "Buleleng", "Bulukumba", "Bulungan", "Bungo", "Buol", "Buru", "Buru Selatan", "Buton", "Buton Selatan",
    "Buton Tengah", "Buton Utara", "Ciamis", "Cianjur", "Cilacap", "Cilegon", "Cirebon", "Dairi", "Deiyai",
    "Deli Serdang", "Demak", "Denpasar", "Depok", "Dharmasraya", "Dogiyai", "Dompu", "Donggala", "Dumai",
    "Empat Lawang", "Ende", "Enrekang", "Fak Fak", "Flores Timur", "Garut", "Gayo Lues", "Gianyar", "Gorontalo",
    "Gorontalo Utara", "Gowa", "Gresik", "Grobogan", "Gunung Mas", "Gunungkidul", "Gunungsitoli",
    "Halmahera Barat", "Halmahera Selatan", "Halmahera Tengah", "Halmahera Timur", "Halmahera Utara",
    "Hulu Sungai Selatan", "Hulu Sungai Tengah", "Hulu Sungai Utara", "Humbang Hasundutan", "Indragiri Hilir",
    "Indragiri Hulu", "Indramayu", "Intan Jaya", "Jakarta Barat", "Jakarta Pusat", "Jakarta Selatan",
    "Jakarta Timur", "Jakarta Utara", "Jambi", "Jayapura", "Jayawijaya", "Jember", "Jembrana", "Jeneponto",
    "Jepara", "Jombang", "Kaimana", "Kampar", "Kapuas", "Kapuas Hulu", "Karanganyar", "Karangasem", "Karawang",
    "Karimun", "Karo", "Katingan", "Kaur", "Kayong Utara", "Kebumen", "Kediri", "Keerom", "Kendal", "Kendari",
    "Kep. Siau Tagulandang Biaro", "Kepahiang", "Kepulauan Anambas", "Kepulauan Aru", "Kepulauan Mentawai",
    "Kepulauan Meranti", "Kepulauan Sangihe", "Kepulauan Selayar", "Kepulauan Seribu", "Kepulauan Sula",
    "Kepulauan Talaud", "Kepulauan Tanimbar", "Kepulauan Yapen", "Kerinci", "Ketapang", "Klaten", "Klungkung",
    "Kolaka", "Kolaka Timur", "Kolaka Utara", "Konawe", "Konawe Kepulauan", "Konawe Selatan", "Konawe Utara",
    "Kotabaru", "Kotamobagu", "Kotawaringin Barat", "Kotawaringin Timur", "Kuantan Singingi", "Kubu Raya",
    "Kudus", "Kulon Progo", "Kuningan", "Kupang", "Kutai Barat", "Kutai Kartanegara", "Kutai Timur",
    "Labuhanbatu", "Labuhanbatu Selatan", "Labuhanbatu Utara", "Lahat", "Lamandau", "Lamongan", "Lampung Barat",
    "Lampung Selatan", "Lampung Tengah", "Lampung Timur", "Lampung Utara", "Landak", "Langkat", "Langsa",
    "Lanny Jaya", "Lebak", "Lebong", "Lembata", "Lhokseumawe", "Lima Puluh Kota", "Lingga", "Lombok Barat",
    "Lombok Tengah", "Lombok Timur", "Lombok Utara", "Lubuk Linggau", "Lumajang", "Luwu", "Luwu Timur",
    "Luwu Utara", "Madiun", "Magelang", "Magetan", "Mahakam Ulu", "Majalengka", "Majene", "Makassar", "Malaka",
    "Malang", "Malinau", "Maluku Barat Daya", "Maluku Tengah", "Maluku Tenggara", "Mamasa", "Mamberamo Raya",
    "Mamberamo Tengah", "Mamuju", "Mamuju Tengah", "Manado", "Mandailing Natal", "Manggarai", "Manggarai Barat",
    "Manggarai Timur", "Manokwari", "Manokwari Selatan", "Mappi", "Maros", "Mataram", "Maybrat", "Medan",
    "Melawi", "Mempawah", "Merangin", "Merauke", "Mesuji", "Metro", "Mimika", "Minahasa", "Minahasa Selatan",
    "Minahasa Tenggara", "Minahasa Utara", "Mojokerto", "Morowali", "Morowali Utara", "Muara Enim",
    "Muaro Jambi", "Mukomuko", "Muna", "Muna Barat", "Murung Raya", "Musi Banyuasin", "Musi Rawas",
    "Musi Rawas Utara", "Nabire", "Nagan Raya", "Nagekeo", "Natuna", "Nduga", "Ngada", "Nganjuk", "Ngawi",
    "Nias", "Nias Barat", "Nias Selatan", "Nias Utara", "Nunukan", "Ogan Ilir", "Ogan Komering Ilir",
    "Ogan Komering Ulu", "Ogan Komering Ulu Selatan", "Ogan Komering Ulu Timur", "Pacitan", "Padang",
    "Padang Lawas", "Padang Lawas Utara", "Padang Panjang", "Padang Pariaman", "Padangsidimpuan", "Pagar Alam",
    "Pakpak Bharat", "Palangkaraya", "Palembang", "Palopo", "Palu", "Pamekasan", "Pandeglang", "Pangandaran",
    "Pangkajene dan Kepulauan", "Pangkal Pinang", "Paniai", "Parepare", "Pariaman", "Parigi Moutong", "Pasaman",
    "Pasaman Barat", "Pasangkayu", "Paser", "Pasuruan", "Pati", "Payakumbuh", "Pegunungan Arfak",
    "Pegunungan Bintang", "Pekalongan", "Pekanbaru", "Pelalawan", "Pemalang", "Pematangsiantar",
    "Penajam Paser Utara", "Penukal Abab Lematang Ilir", "Pesawaran", "Pesisir Barat", "Pesisir Selatan", "Pidie",
    "Pidie Jaya", "Pinrang", "Pohuwato", "Polewali Mandar", "Ponorogo", "Pontianak", "Poso", "Prabumulih",
    "Pringsewu", "Probolinggo", "Pulang Pisau", "Pulau Morotai", "Pulau Taliabu", "Puncak", "Puncak Jaya",
    "Purbalingga", "Purwakarta", "Purworejo", "Raja Ampat", "Rejang Lebong", "Rembang", "Rokan Hilir",
    "Rokan Hulu", "Rote Ndao", "Sabang", "Sabu Raijua", "Salatiga", "Samarinda", "Sambas", "Samosir", "Sampang",
    "Sanggau", "Sarmi", "Sarolangun", "Sawahlunto", "Sekadau", "Seluma", "Semarang", "Seram Bagian Barat",
    "Seram Bagian Timur", "Serang", "Serdang Bedagai", "Seruyan", "Siak", "Sibolga", "Sidenreng Rappang",
    "Sidoarjo", "Sigi", "Sijunjung", "Sikka", "Simalungun", "Simeulue", "Singkawang", "Sinjai", "Sintang",
    "Situbondo", "Sleman", "Solok", "Solok Selatan", "Soppeng", "Sorong", "Sorong Selatan", "Sragen", "Subang",
    "Subulussalam", "Sukabumi", "Sukamara", "Sukoharjo", "Sumba Barat", "Sumba Barat Daya", "Sumba Tengah",
    "Sumba Timur", "Sumbawa", "Sumbawa Barat", "Sumenep", "Sungai Penuh", "Supiori", "Surabaya", "Surakarta",
    "Tabalong", "Tabanan", "Takalar", "Tambrauw", "Tana Tidung", "Tana Toraja", "Tanah Bumbu", "Tanah Datar",
    "Tanah Laut", "Tangerang", "Tangerang Selatan", "Tanggamus", "Tanjung Jabung Barat", "Tanjung Jabung Timur",
    "Tanjung Pinang", "Tanjungbalai", "Tapanuli Selatan", "Tapanuli Tengah", "Tapanuli Utara", "Tapin", "Tarakan",
    "Tasikmalaya", "Tebing Tinggi", "Tebo", "Tegal", "Teluk Bintuni", "Teluk Wondama", "Temanggung", "Ternate",
    "Tidore Kepulauan", "Timor Tengah Selatan", "Timor Tengah Utara", "Toba", "Tojo Una Una", "Toli-Toli",
    "Tolikara", "Tomohon", "Toraja Utara", "Trenggalek", "Tual", "Tuban", "Tulang Bawang", "Tulang Bawang Barat",
    "Tulungagung", "Wajo", "Wakatobi", "Waropen", "Way Kanan", "Wonogiri", "Wonosobo", "Yahukimo", "Yalimo",
    "Yogyakarta",
)

# Out-of-area names that are also everyday words or local place names inside Bandung Raya
# (e.g. "batu", "malang", "lebak", "Karanganyar" in Astanaanyar, "Kota Baru Parahyangan").
# They count only with a Kabupaten/Kota/Pemkab/Pemkot prefix.
PREFIX_ONLY = frozenset({
    "Banjar", "Batang", "Batu", "Bima", "Bone", "Buru", "Ende", "Karanganyar", "Karo", "Kaur", "Ketapang",
    "Kotabaru", "Kudus", "Landak", "Lebak", "Lingga", "Malaka", "Malang", "Metro", "Padang", "Palu", "Puncak",
    "Sabang",
})

OUT_AREAS = (
    "aceh", "sumatera utara", "sumut", "sumatera barat", "sumbar", "riau", "kepulauan riau", "kepri",
    "sumatera selatan", "sumsel", "lampung", "bangka belitung", "babel", "dki jakarta", "jakarta", "jabodetabek",
    "bodebek", "jawa tengah", "jateng", "di yogyakarta", "diy", "jogja", "jogjakarta", "jawa timur", "jatim",
    "banten", "bali", "nusa tenggara barat", "ntb", "nusa tenggara timur", "ntt", "kalimantan", "kalbar",
    "kalteng", "kalsel", "kaltim", "kaltara", "sulawesi", "sulut", "sulteng", "sulsel", "sultra", "sulbar",
    "maluku", "malut", "papua", "sumatera", "sumatra", "priangan timur", "ciayumajakuning", "pantura",
    "malang raya", "solo raya", "solo",
)

_REGION_PREFIXES = ("kabupaten", "kab.", "kab", "kota", "pemkab", "pemkot", "kota administrasi")


def normalize(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[‐-―_/\-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


@dataclass(frozen=True)
class Place:
    name: str
    kind: str  # region | district | ambiguous | out
    region: str | None = None
    regions: tuple[str, ...] = ()


def _entries():
    entries = []
    for region, aliases in REGION_ALIASES.items():
        for alias in aliases:
            entries.append((alias, Place(region, "region", region, (region,))))
    by_name = {}
    for region, names in DISTRICTS.items():
        for name in names:
            by_name.setdefault(name, []).append(region)
    for name, regions in by_name.items():
        kind = "ambiguous" if name in AMBIGUOUS_DISTRICTS else "district"
        region = regions[0] if len(regions) == 1 else None
        place = Place(name, kind, region, tuple(regions))
        variants = {name.lower(), name.lower().replace(" ", "")} | set(DISTRICT_VARIANTS.get(name, ()))
        for variant in variants:
            entries.append((variant, place))
    for name in OUT_REGIONS:
        label = name
        base = normalize(name)
        for prefix in _REGION_PREFIXES:
            entries.append((f"{prefix} {base}", Place(label, "out")))
        if name not in PREFIX_ONLY:
            entries.append((base, Place(label, "out")))
    for area in OUT_AREAS:
        entries.append((area, Place(area.title() if len(area) > 4 else area.upper(), "out")))
    # Longest alias first so "kabupaten bandung barat" wins over "kabupaten bandung" and "bandung".
    entries.sort(key=lambda item: len(item[0]), reverse=True)
    return [(re.compile(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"), place) for alias, place in entries]


_ENTRIES = _entries()


@dataclass
class Scan:
    inside: list[Place] = field(default_factory=list)
    ambiguous: list[Place] = field(default_factory=list)
    outside: list[Place] = field(default_factory=list)


def scan(text: str) -> Scan:
    """Return every gazetteer place named in text, longest match first, without overlaps."""
    norm = normalize(text)
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, Place]] = []
    for pattern, place in _ENTRIES:
        for match in pattern.finditer(norm):
            start, end = match.span()
            if any(start < b and a < end for a, b in taken):
                continue
            taken.append((start, end))
            found.append((start, place))
    result = Scan()
    for _, place in sorted(found, key=lambda item: item[0]):
        bucket = {"out": result.outside, "ambiguous": result.ambiguous}.get(place.kind, result.inside)
        if place not in bucket:
            bucket.append(place)
    return result


# Publisher part of a dateline: a domain ("KOMPAS.com", "TRIBUNJABAR.ID") or a wire/brand name.
_PUBLISHER_TOKEN = re.compile(r"[a-z0-9-]+\.[a-z]{2,}|\bantara\b|\bkompas\b|\btribun|\bdetik|\bliputan6|\bpikiran rakyat\b", re.I)
_DATELINE = re.compile(r"^\s*(?P<head>[^\n\-–—]{2,60}?)\s*(?:-{1,2}|–|—)\s+")


def split_dateline(summary: str) -> tuple[str, str]:
    """Split a news lede such as "BANDUNG, KOMPAS.com - ..." into (dateline place, body)."""
    text = summary or ""
    match = _DATELINE.match(text)
    if not match:
        return "", text
    head = match.group("head")
    parts = [p.strip() for p in re.split(r",|\(|\)", head) if p.strip()]
    places = [p for p in parts if not _PUBLISHER_TOKEN.search(p)]
    looks_like_dateline = (
        len(head.split()) <= 6
        and (len(parts) > len(places) or head.isupper() or (places and all(scan(p).inside or scan(p).outside or scan(p).ambiguous for p in places)))
    )
    if not looks_like_dateline:
        return "", text
    return " ".join(places), text[match.end():]


@dataclass(frozen=True)
class Location:
    status: str  # in | out | mixed | ambiguous | dateline | none
    region: str | None = None
    district: str | None = None
    names: tuple[str, ...] = ()
    outside: tuple[str, ...] = ()

    @property
    def label(self) -> str | None:
        if self.status != "in":
            return None
        short = (self.region or "").replace("Kabupaten ", "Kab. ")
        if self.district and short:
            return f"{self.district}, {short}"
        return self.district or short or None


def _pick(places: list[Place]):
    """Most specific district and its region; region named explicitly wins over a guess."""
    regions = [p.region for p in places if p.kind == "region" and p.region != BANDUNG_GENERIC]
    districts = [p for p in places if p.kind in ("district", "ambiguous")]
    district = districts[0] if districts else None
    region = None
    if district is not None:
        if district.region:
            region = district.region
        else:
            region = next((r for r in regions if r in district.regions), None)
    if region is None and regions:
        region = regions[0]
    if region is None and any(p.region == BANDUNG_GENERIC for p in places):
        region = BANDUNG_GENERIC
    return region, district.name if district else None


def locate(title: str, body: str, dateline: str = "") -> Location:
    """Decide where the incident in a headline + lede happened."""
    t, b = scan(title), scan(body)
    inside = t.inside + [p for p in b.inside if p not in t.inside]
    ambiguous = t.ambiguous + [p for p in b.ambiguous if p not in t.ambiguous]
    outside = t.outside + [p for p in b.outside if p not in t.outside]
    names = tuple(dict.fromkeys(p.name for p in inside + ambiguous))
    out_names = tuple(dict.fromkeys(p.name for p in outside))
    if outside and (inside or ambiguous):
        return Location("mixed", names=names, outside=out_names)
    if outside:
        return Location("out", names=names, outside=out_names)
    if inside:
        region, district = _pick(inside + ambiguous)
        return Location("in", region, district, names)
    if ambiguous:
        return Location("ambiguous", names=names)
    if dateline:
        d = scan(dateline)
        if d.outside and not d.inside:
            return Location("out", outside=tuple(p.name for p in d.outside))
        if d.inside:
            return Location("dateline", names=tuple(p.name for p in d.inside))
    return Location("none")
