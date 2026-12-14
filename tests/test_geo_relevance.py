import pytest

from ai_news_sppg.geo import AMBIGUOUS_DISTRICTS, DESA_NAMESAKES, DISTRICTS, OUT_REGIONS, locate, scan, split_dateline
from ai_news_sppg.models import Article
from ai_news_sppg.relevance import classify, incident_status, is_correction, strict_fallback


def test_gazetteer_matches_kepmendagri_counts():
    counts = {region: len(names) for region, names in DISTRICTS.items()}
    assert counts == {"Kota Bandung": 30, "Kabupaten Bandung": 31, "Kabupaten Bandung Barat": 16,
                      "Kota Cimahi": 3, "Kabupaten Sumedang": 26}
    assert set(AMBIGUOUS_DISTRICTS) <= {n for names in DISTRICTS.values() for n in names}
    assert not {"Bandung", "Bandung Barat", "Cimahi", "Sumedang"} & set(OUT_REGIONS)


def decide(title, summary=""):
    return classify(Article(title, "https://news.example/a", summary))


# Headline patterns modelled on real coverage (titles rephrased; locations and structure kept).
@pytest.mark.parametrize("title,summary,decision,label", [
    ("Diduga Keracunan MBG, 14 Siswa SD di Bandung Barat Dilarikan ke RS", "", "relevant", "Kab. Bandung Barat"),
    ("33 Orang Diduga Keracunan MBG di Padalarang, Sampel Makanan Diperiksa", "", "relevant", "Padalarang, Kab. Bandung Barat"),
    ("30 Siswa Sakit Usai Santap MBG, SPPG Padalarang Sebut Sesuai SOP", "", "relevant", "Padalarang, Kab. Bandung Barat"),
    ("Sejumlah Siswa dan Guru di Kota Cimahi Diduga Alami Keracunan MBG", "", "relevant", "Kota Cimahi"),
    ("Siswa di Jatinangor keracunan usai santap MBG", "", "relevant", "Jatinangor, Kab. Sumedang"),
    ("Puluhan siswa SD di Ranca Bali keracunan MBG", "", "relevant", "Rancabali, Kab. Bandung"),
    ("Ratusan Siswa Keracunan MBG, BGN Minta Maaf",
     "TRIBUNJABAR.ID, BANDUNG - Ratusan siswa di Kecamatan Cipongkor, Kabupaten Bandung Barat, mengalami mual",
     "relevant", "Cipongkor, Kab. Bandung Barat"),
    # Outside Bandung Raya, even when a Bandung-based outlet files the story.
    ("Tembus 432 Korban, Dinkes Kota Cirebon Ungkap Pasien Dugaan Keracunan MBG",
     "BANDUNG, KOMPAS.com - Dinas Kesehatan Kota Cirebon mencatat", "irrelevant", None),
    ("Pemkab Landak Tanggung Pengobatan Siswa-Guru Diduga Keracunan MBG", "", "irrelevant", None),
    # Never published: mixed, ambiguous, dateline-only, prevention, research, no location.
    ("Pemkab Pati Tetapkan KLB Dugaan Keracunan MBG, Bandung Barat Pernah Lakukan Hal Serupa", "", "uncertain", None),
    ("Korban keracunan MBG asal Garut dirujuk ke RSHS Bandung", "", "uncertain", None),
    ("Puluhan Siswa di Cisarua Keracunan MBG", "", "uncertain", None),
    ("Ratusan Siswa Keracunan MBG, BGN Minta Maaf", "BANDUNG, KOMPAS.com - Dinas Kesehatan Jawa Barat mencatat kasus", "uncertain", None),
    ("Cegah Keracunan MBG, Pemkot Bandung Perketat Pengawasan SPPG", "", "uncertain", None),
    ("Peneliti ITB Bandung Ungkap Penyebab Keracunan MBG", "", "uncertain", None),
    ("Puluhan Siswa di Landak Diduga Keracunan MBG", "", "uncertain", None),
    ("Kala DJ MBG Jadi Menu Sore di Festival", "", "uncertain", None),
    ("Dosen Penggugat Anggaran MBG ke MK Kini Narik Ojol", "", "irrelevant", None),
])
def test_real_headline_patterns(title, summary, decision, label):
    result = decide(title, summary)
    assert result.decision == decision, result.reasons
    assert result.location_label == label


def test_ambiguous_district_needs_an_unambiguous_bandung_raya_place():
    assert decide("Puluhan Siswa di Cisarua Keracunan MBG").decision == "uncertain"
    corroborated = decide("Puluhan Siswa di Cisarua Keracunan MBG", "Cisarua, Kabupaten Bandung Barat")
    assert corroborated.decision == "relevant"
    assert corroborated.location_label == "Cisarua, Kab. Bandung Barat"


def test_longest_place_wins_and_prefix_only_names():
    found = scan("Pemkab Bandung Barat dan Kota Baru Parahyangan")
    assert [p.name for p in found.inside] == ["Kabupaten Bandung Barat", "Padalarang"]
    # "batu" and "malang" are everyday words; they only count as places with a Kota/Kabupaten prefix.
    assert scan("nasib malang siswa terkena batu").outside == []
    assert [p.name for p in scan("Kota Batu dan Kabupaten Malang").outside] == ["Batu", "Malang"]


def test_dateline_is_split_from_lede():
    assert split_dateline("BANDUNG, KOMPAS.com - Isi berita")[0] == "BANDUNG"
    assert split_dateline("Bandung (ANTARA) - Isi berita")[0] == "Bandung"
    assert split_dateline("TRIBUNJABAR.ID, CIMAHI - Isi")[0] == "CIMAHI"
    assert split_dateline("Puluhan siswa keracunan menu MBG pada Senin pagi - kata warga")[0] == ""


def test_title_location_with_out_of_area_lede_is_not_published():
    where = locate("Siswa di Cimahi keracunan MBG", "Kasus serupa juga terjadi di Garut.")
    assert where.status == "mixed"


def test_status_is_conservative_and_never_confirmed():
    assert incident_status("Dinkes periksa sampel makanan MBG") == "under_investigation"
    assert incident_status("Diduga keracunan MBG") == "suspected"
    assert incident_status("Hasil lab memastikan keracunan MBG") == "under_investigation"
    assert incident_status("Siswa keracunan MBG") == "reported"
    assert decide("Siswa di Kota Bandung terbukti positif keracunan MBG").incident_status != "confirmed"


def test_rumah_sakit_alone_is_not_an_illness_signal():
    assert decide("MBG untuk pasien rumah sakit di Kota Bandung").decision == "uncertain"


# The 13 Sep 2026 card from the first live crawl: "Ngamprah" is the dateline after the photo credit.
CARD3_SUMMARY = ("Sejumlah warga Cipeundeuy, Kabupaten Bandung Barat, dirawat di puskesmas setelah diduga keracunan menu MBG. "
                 "(Beritasatu.com/Aep) Ngamprah, Beritasatu.com - Enam pasien dugaan keracunan MBG di Bandung Barat masih "
                 "dirawat di rumah sakit.")


def test_dateline_after_a_photo_caption_is_not_the_incident_location():
    result = decide("Dugaan Keracunan MBG di Bandung Barat, 6 Pasien Masih Dirawat di RS", CARD3_SUMMARY)
    assert result.decision == "relevant", result.reasons
    assert result.location_label == "Kab. Bandung Barat"
    assert "Ngamprah" not in result.evidence


def test_dateline_is_split_inside_the_lede():
    dateline, body = split_dateline(CARD3_SUMMARY)
    assert dateline == "Ngamprah"
    assert body == ("Sejumlah warga Cipeundeuy, Kabupaten Bandung Barat, dirawat di puskesmas setelah diduga keracunan "
                    "menu MBG. (Beritasatu.com/Aep) Enam pasien dugaan keracunan MBG di Bandung Barat masih dirawat di "
                    "rumah sakit.")
    # Bing snippets can stop right after the dateline.
    assert split_dateline("Warga dirawat usai menyantap menu MBG. (Beritasatu.com/Aep) Ngamprah, Beritasatu.com ...") == (
        "Ngamprah", "Warga dirawat usai menyantap menu MBG. (Beritasatu.com/Aep)")
    # After a sentence, even a short one that a leading dateline would otherwise swallow.
    assert split_dateline("Siswa dirawat. Bandung (ANTARA) - Dinas Kesehatan memeriksa sampel.") == (
        "Bandung", "Siswa dirawat. Dinas Kesehatan memeriksa sampel.")
    # A place followed by anything but a media name is text, so it still counts as a location.
    text = "Siswa dilarikan ke puskesmas usai makan siang di sekolah. Cipeundeuy, Kabupaten Bandung Barat - warga panik."
    assert split_dateline(text) == ("", text)


def test_desa_namesakes_follow_the_gazetteer():
    for name, regions in DESA_NAMESAKES.items():
        own = {region for region, names in DISTRICTS.items() if name in names}
        assert own and own <= set(regions) <= set(DISTRICTS), name


@pytest.mark.parametrize("title,summary,label", [
    # A desa namesake never becomes the district; it only narrows the region.
    ("Siswa SD di Andir keracunan MBG", "", "Bandung"),
    ("Siswa di Batununggal keracunan MBG", "", "Kota Bandung"),
    ("Keracunan MBG di Desa Cipeundeuy", "Desa Cipeundeuy, Kecamatan Padalarang, Kabupaten Bandung Barat",
     "Padalarang, Kab. Bandung Barat"),
    # A kecamatan name shared with one outside Bandung Raya needs its own kab/kota.
    ("Siswa di Pacet keracunan MBG", "Pacet, Kabupaten Bandung", "Pacet, Kab. Bandung"),
])
def test_label_skips_desa_namesakes_and_unconfirmed_twins(title, summary, label):
    result = decide(title, summary)
    assert result.decision == "relevant", result.reasons
    assert result.location_label == label


def test_namesake_rules_change_labels_not_decisions():
    assert decide("Puluhan Siswa di Cipeundeuy Keracunan MBG").decision == "uncertain"
    assert decide("Puluhan Siswa di Cisarua Keracunan MBG").decision == "uncertain"
    assert decide("Puluhan Siswa di Andir Keracunan MBG").decision == "relevant"


@pytest.mark.parametrize("place", ["Jatinangor", "Cimanggung", "Sukasari", "Tanjungsari", "Pamulihan"])
def test_only_the_five_sumedang_districts_are_in_scope(place):
    result = decide(f"Siswa di Kecamatan {place}, Sumedang, mual setelah makan MBG")
    assert (result.decision, result.location_label) == ("relevant", f"{place}, Kab. Sumedang")


@pytest.mark.parametrize("headline", [
    "Siswa di Sukajadi keracunan MBG, Pemkab Sumedang kirim bantuan",
    "Siswa di Cilengkrang keracunan MBG",
    "Siswa di Cisarua keracunan MBG, Dinkes Kota Cimahi turun tangan",
    "Siswa di Sumedang keracunan MBG",
    "Siswa di Desa Tanjungsari, Sumedang keracunan MBG",
    "Siswa di Cisarua, Kabupaten Sumedang keracunan MBG",
    "Siswa di Paseh, Kabupaten Sumedang keracunan MBG",
    "Siswa di Wado dan Jatinangor keracunan MBG",
    "Siswa di Jatinangor dan Padalarang keracunan MBG",
    "Siswa di Cimahi tidak sakit setelah santap MBG",
    "Benarkah siswa Cimahi keracunan MBG?",
    "Siswa di Padalarang bukan keracunan MBG",
    "Dinkes: MBG bukanlah penyebab keracunan siswa Cimahi",
    "Siswa di Pamulihan keracunan MBG",
    "Siswa di Tanjungsari, Bogor keracunan MBG",
    "Siswa di Sukasari dan Cimahi keracunan MBG",
    "Pelatihan bagi 30 siswa di Cimahi untuk mencegah keracunan MBG",
    "Dinkes Bandung bantah kabar keracunan MBG",
    "Tidak ada korban keracunan MBG di Cimahi",
    "Siswa di Cimahi keracunan usai jajan, bukan usai menyantap MBG",
])
def test_namesakes_mixed_reports_and_non_incidents_are_withheld(headline):
    assert decide(headline).decision != "relevant"


@pytest.mark.parametrize("headline, expected", [
    ("Dinkes Cimahi: siswa keracunan bukan akibat MBG", True),
    ("Hasil lab di Kota Bandung: MBG bukan penyebab keracunan siswa", True),
    ("Siswa di Kota Bandung sakit, Mensos: tidak disebabkan oleh makanan dari SPPG", True),
    ("Warga Cimahi: keracunan siswa bukan akibat MBG", False),
    ("Dinkes Cimahi: apakah MBG bukan penyebab keracunan?", False),
    ("Dinkes Cimahi: siswa diduga keracunan MBG", False),
    ("Dinkes Garut: siswa keracunan bukan akibat MBG", False),
])
def test_only_explicit_local_attributed_corrections(headline, expected):
    assert is_correction(Article(headline, "https://example.invalid/berita/100")) is expected


def test_fallback_requires_a_single_clear_sentence():
    assert strict_fallback(Article("Pelajar di Cimahi muntah setelah makan MBG", "https://example.invalid/x"))
    assert not strict_fallback(Article("Keracunan MBG di Kota Bandung", "https://example.invalid/x"))
    assert not strict_fallback(Article("Siswa keracunan MBG", "https://example.invalid/x", "Dinkes Cimahi menyelidiki."))
