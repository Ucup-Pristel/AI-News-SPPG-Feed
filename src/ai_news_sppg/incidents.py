"""Conservative links between reports, follow-ups and corrections of an incident."""

import re
from datetime import date, datetime, timedelta, timezone

from .geo import BANDUNG_GENERIC, DESA_NAMESAKES, KAB_BANDUNG, KOTA_BANDUNG, locate, split_dateline
from .storage import PUBLISHABLE

WIB = timezone(timedelta(hours=7))
WINDOW = timedelta(days=4)

_MONTHS = "januari februari maret april mei juni juli agustus september oktober november desember".split()
_MONTH = {name: i for i, name in enumerate(_MONTHS, 1)}
_MONTH.update({name[:3]: i for i, name in enumerate(_MONTHS, 1)})
_MONTH.update(ags=8, sept=9)
_DATE = re.compile(
    rf"\b(?:(?P<d>\d{{1,2}})\s+(?P<m>{'|'.join(_MONTH)})\.?\s+(?P<y>20\d\d)"
    r"|(?P<day>\d{1,2})[/-](?P<month>\d{1,2})[/-](?P<year>20\d\d)|(?P<iso>20\d\d-\d\d-\d\d))\b")
_EVENT = re.compile(r"\b(?:terjadi|bermula|tanggal kejadian|keracunan|mual|muntah|diare|jatuh sakit|mengalami gejala|"
                    r"(?:menyantap|mengonsumsi|santap) (?:menu )?mbg)\b")
_OTHER = re.compile(r"\b(?:diperbarui|diberitakan|diterbitkan|dilaporkan|disampaikan|menyampaikan|"
                    r"mengatakan|kata|ujar|menjelaskan|menegaskan|keterangan|wawancara|jumpa pers|"
                    r"mengecek|meninjau|mengunjungi|dirawat|diperiksa|pemeriksaan|hasil|bertambah|"
                    r"meningkat|tercatat|hingga|sampai|update|foto|ilustrasi|menyelidiki|memeriksa|"
                    r"mengumumkan|mendata|memastikan|konferensi|sampel|dipulangkan|menyebutkan|"
                    r"dipublikasikan|tayang|terbit|dimuat|dikonfirmasi|dikutip|ditemui|diunggah)\b")
_DATE_FIRST = re.compile(r"\b(?:pada|sejak) (?:hari )?(?:(?:senin|selasa|rabu|kamis|jum['’]?at|sabtu|minggu)\b)?[ ,(]*$")


def _event_date(title, body, published):
    """Only a date tied to the occurrence. An update, quotation or dateline is not evidence."""
    dates = set()
    for part in (title, body):
        text = " ".join(part.lower().split())
        for match in _DATE.finditer(text):
            left = re.split(r"[.!?;]", text[:match.start()])[-1][-125:]
            right = re.split(r"[.!?;]", text[match.end():], 1)[0][:110]
            # An explicit occurrence verb can start a new clause after a statement.
            if "terjadi" in left:
                left = left[left.rfind("terjadi"):]
            after = _EVENT.search(right)
            if _OTHER.search(left) or not (
                _EVENT.search(left) or (_DATE_FIRST.search(left) and after and not _OTHER.search(right[:after.start()]))
            ):
                continue
            try:
                if match["iso"]:
                    when = date.fromisoformat(match["iso"])
                elif match["m"]:
                    when = date(int(match["y"]), _MONTH[match["m"]], int(match["d"]))
                else:
                    when = date(int(match["year"]), int(match["month"]), int(match["day"]))
            except ValueError:
                continue
            if when <= published.date():
                dates.add(when)
    return dates.pop() if len(dates) == 1 else None


# A number or proper name distinguishes schools; "siswa SD di ..." gives only a level.
_SCHOOL = re.compile(r"\b(sd|smp|sma|smk|mi|mts|ma|tk)(?: ?(?:negeri|n|swasta))?\b")
_STOP = set("di dan atau yang ini itu diduga alami mengalami usai setelah keracunan sakit mual muntah "
            "dilarikan dirawat jadi menjadi pada akibat bukan tidak dari sebut bantah makan santap "
            "mbg sppg kota kabupaten kecamatan desa hingga sampai masih kembali ikut terkena bertambah "
            "meningkat sembuh dipulangkan pusing diare gejala dilaporkan disebut dibawa".split())
_LOCAL = re.compile(r"\b(?:" + "|".join(name.lower() for name in DESA_NAMESAKES) + r")\b")
_FOLLOWUP = re.compile(r"\b(?:bertambah|meningkat|terbaru|update|lanjutan|masih dirawat|sampel|hasil lab|"
                       r"minta maaf|pulang|dipulangkan|sembuh|investigasi|diselidiki)\b")
_REPEAT = re.compile(r"\b(?:lagi|kembali terjadi|kembali keracunan|kasus baru|insiden baru)\b")
_COUNT = re.compile(r"\b(\d{1,4}) (?:orang|siswa|pelajar|murid|korban|santri|anak|warga|pasien)\b")


def _name(text):
    words = []
    for word in re.findall(r"\w+", re.split(r"[,.:;!?]", text, 1)[0])[:3]:
        if word in _STOP:
            break
        words.append(str(int(word)) if word.isdecimal() and len(word) < 5 else word)
    return " ".join(words)


class _Report:
    def __init__(self, row, published):
        self.row = row
        self.published = published
        title = row["title"] or ""
        dateline, body = split_dateline(row["summary"] or "")
        self.region, self.district = row["location_region"], row["location_district"]
        if not (self.region or self.district):  # Uncertain denials have no public location.
            where = locate(title, body, dateline)
            self.region, self.district = where.region, where.district
        self.event = _event_date(title, body, published)
        if not self.event and row["incident_date"]:
            self.event = date.fromisoformat(row["incident_date"])
        text = " ".join(f"{title}. {body}".lower().split())
        self.levels, self.schools = set(), set()
        for match in _SCHOOL.finditer(text):
            level = match[1]
            self.levels.add(level)
            name = _name(text[match.end():])
            # "SDN 01 Padalarang" and "SD Negeri 1 di Padalarang" name the same school.
            if self.district:
                name = name.removesuffix(" " + self.district.lower())
            if name:
                self.schools.add((level, name))
        if "sekolah rakyat" in text:
            self.schools.add(("sekolah", "rakyat"))
        self.local = set(_LOCAL.findall(text)) | set(re.findall(r"\b(?:desa|kelurahan) (\w+)", text))
        self.counts = set(_COUNT.findall(text))
        self.pupils = bool(re.search(r"\b(?:siswa|murid|pelajar)\b", text))
        self.followup = bool(_FOLLOWUP.search(text))
        self.repeat = bool(_REPEAT.search(title.lower()))
        self.hospital = bool(re.search(r"\b(?:rs|rumah sakit|dirawat)\b", text))
        self.still_in_care = "masih dirawat" in text
        self.staff_and_pupils = self.pupils and "guru" in text


def _conflict(a, b):
    if a.region and b.region and a.region != b.region:
        regions = {a.region, b.region}
        if regions not in ({BANDUNG_GENERIC, KOTA_BANDUNG}, {BANDUNG_GENERIC, KAB_BANDUNG}):
            return True
    if a.district and b.district and a.district != b.district:
        return True
    if a.event and b.event and a.event != b.event:
        return True
    return any(x and y and x.isdisjoint(y) for x, y in (
        (a.schools, b.schools), (a.levels, b.levels), (a.local, b.local)))


def _strength(a, b, strict):
    if not ((a.region and b.region) or (a.district and a.district == b.district)):
        return 0
    same_date = a.event and a.event == b.event
    if not same_date and a.repeat != b.repeat:
        return 0
    if a.schools & b.schools:
        return 5
    if a.local & b.local:
        return 4
    if a.district and a.district == b.district:
        if same_date or a.counts & b.counts:
            return 4
        return 3 if strict or a.followup or b.followup or a.levels & b.levels else 0
    if a.counts & b.counts and (same_date or a.levels & b.levels or (a.pupils and b.pupils)):
        return 3
    if strict:
        return 0
    # A distinctive combination of victims, or a hospital progress report, can link
    # a less specific first headline. Never use just the city and publication time.
    if a.staff_and_pupils and b.staff_and_pupils and (a.followup or b.followup):
        return 2
    if a.hospital and b.hospital and (a.still_in_care or b.still_in_care):
        return 1
    return 0


def _match(report, groups, window, correction=False):
    candidates = []
    for key, group in groups.items():
        if any(_conflict(report, other) for other in group):
            continue
        # Bound the entire undated span, not the gap to the most recent update.
        # Explicit dates instead anchor even a follow-up published weeks later.
        members = [*group, report]
        dates = {r.event for r in members if r.event}
        if len(dates) > 1:
            continue
        if correction and not report.event and all(report.published < r.published for r in group):
            # A previous correction on file is not a veto on a new incident.
            continue
        if dates:
            event = dates.pop()
            if any(not timedelta(0) <= r.published.date() - event <= window for r in members if not r.event):
                continue
        else:
            times = [r.published for r in members]
            if max(times) - min(times) > window:
                continue
        strict = correction or any(r.row["withdrawn"] for r in group)
        strength = max(_strength(report, other, strict) for other in group)
        if strength:
            candidates.append((strength, key))
    candidates.sort(reverse=True)
    if candidates and (len(candidates) == 1 or candidates[0][0] > candidates[1][0]):
        return candidates[0][1]
    return None


def _reports(rows):
    for row in rows:
        try:
            when = datetime.fromisoformat(row["published"] or "")
            if not when.tzinfo:
                when = when.replace(tzinfo=timezone.utc)
            when = when.astimezone(WIB)
        except (ValueError, OverflowError):
            continue
        yield _Report(row, when)


def assign_incident_keys(store, window=WINDOW) -> int:
    """Keep existing keys stable, using withdrawn reports as anchors for later sightings."""
    rows = store.rows()
    taken = {r["incident_key"] for r in rows if r["incident_key"]}
    groups, pending = {}, []
    for report in _reports(r for r in rows if r["withdrawn"] or (
            r["decision"] == "relevant" and r["review_status"] in PUBLISHABLE)):
        row = report.row
        if report.event and row["incident_date"] != report.event.isoformat():
            store.set_fields(row["id"], incident_date=report.event.isoformat())
        if row["incident_key"]:
            groups.setdefault(row["incident_key"], []).append(report)
        elif report.region or report.district:
            pending.append(report)
    for report in sorted(pending, key=lambda r: (r.published, r.row["id"])):
        key = _match(report, groups, window)
        if not key:
            place = report.district or report.region
            slug = re.sub(r"[^a-z0-9]+", "-", place.lower()).strip("-")
            base = f"{slug}-{report.event or report.published:%Y%m%d}"
            key, n = base, 2
            while key in taken:
                key, n = f"{base}-{n}", n + 1
            taken.add(key)
        store.set_fields(report.row["id"], incident_key=key)
        groups.setdefault(key, []).append(report)
    return len(pending)


def withdraw_denied(store, denial_ids: set[str]) -> int:
    """Suppress whole incidents on trusted corrections, including after state reload."""
    rows = store.rows()
    denied = {r["incident_key"] for r in rows if r["incident_key"] and (
        r["withdrawn"] or r["id"] in denial_ids)}
    corrections = [r for r in rows if r["id"] in denial_ids and not r["incident_key"]]
    if corrections:
        groups = {}
        for report in _reports(r for r in rows if r["incident_key"] and r["decision"] == "relevant"):
            groups.setdefault(report.row["incident_key"], []).append(report)
        for correction in _reports(corrections):
            key = _match(correction, groups, WINDOW, correction=True)
            if key:
                denied.add(key)
                correction.row["incident_key"] = key
    count = 0
    for row in rows:
        if row["incident_key"] in denied:
            count += row["review_status"] in PUBLISHABLE and not row["withdrawn"]
            store.set_fields(row["id"], incident_key=row["incident_key"], withdrawn="1", review_status="retracted")
    return count
