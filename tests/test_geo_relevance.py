import pytest

from ai_news_sppg.geo import AMBIGUOUS_DISTRICTS, DISTRICTS, OUT_REGIONS, locate, scan, split_dateline
from ai_news_sppg.models import Article
from ai_news_sppg.relevance import classify, incident_status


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
