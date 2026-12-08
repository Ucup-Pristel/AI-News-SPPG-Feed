import re
from .models import Article, Result

PROGRAM = ("mbg", "makanan bergizi gratis")
ILLNESS = ("keracunan", "muntaber", "mual", "diare", "sakit perut", "dirawat", "dilarikan ke rumah sakit")
PLACES = {"Kota Bandung": ("kota bandung",), "Kabupaten Bandung": ("kabupaten bandung", "kab bandung"), "Kabupaten Bandung Barat": ("kabupaten bandung barat", "bandung barat", "kbb"), "Kota Cimahi": ("kota cimahi", "cimahi")}
REJECT = ("pengadaan", "procurement", "anggaran", "rekrut", "pemasok", "supplier", "kebijakan", "edukasi", "sosialisasi", "preventif", "persib", "sepak bola", "pertanian", "benih", "pajak")
EVENT = ("diduga", "suspek", "korban", "sakit", "keracunan", "meninggal", "rawat", "gejala", "diare", "muntah")

def classify(article: Article) -> Result:
    text = f"{article.title} {article.summary}".lower()
    hit = lambda words: [w for w in words if re.search(r"\b" + re.escape(w) + r"\b", text)]
    program, illness = hit(PROGRAM), hit(ILLNESS)
    places = [name for name, aliases in PLACES.items() if any(re.search(r"\b" + re.escape(a) + r"\b", text) for a in aliases)]
    if not places and re.search(r"\bbandung\b", text): places = ["Bandung"]
    evidence = tuple(program + illness + places)
    if hit(REJECT) and not hit(EVENT):
        decision = "irrelevant"
    elif not program or not illness or not hit(EVENT):
        decision = "uncertain" if (program or illness) else "irrelevant"
    elif not places:
        decision = "uncertain"
    else:
        decision = "relevant"
    return Result(article, decision, evidence)
