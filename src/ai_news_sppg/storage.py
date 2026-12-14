import hashlib, json, re, sqlite3
from datetime import datetime, timezone
from .collector import canonical_url

PUBLISHABLE = ("approved", "auto_approved")
_INCIDENT_FIELDS = ("incident_date", "ai_fingerprint", "ai_verdict", "withdrawn")
ARTICLE_COLUMNS = ("id", "source_id", "title", "url", "canonical_url", "summary", "published", "incident_status",
                   "review_status", "collected_at", "incident_key", "discovery_method", "discovery_query",
                   "listing_url", "observed_at", "publisher", "image_url", "image_provenance", "evidence_references",
                   "supporting_sources", "source_url", "location_region", "location_district", "location_label",
                   *_INCIDENT_FIELDS)
# Fields a later sighting of the same URL may fill in when they are still empty. A known value is kept, so the
# same article seen through two sources (e.g. Bing and the publisher RSS) does not flip-flop between runs.
_FILLABLE = tuple(c for c in ARTICLE_COLUMNS if c not in ("id", "canonical_url", "review_status"))
_SETTABLE = frozenset({"review_status", "incident_key", "incident_status", "location_region", "location_district",
                       "location_label", "publisher", "image_url", "image_provenance", *_INCIDENT_FIELDS})


def now(): return datetime.now(timezone.utc).isoformat()
def title_key(v): return re.sub(r'\W+', ' ', (v or '').casefold()).strip()
def stable_id(url, title=''): return hashlib.sha256((canonical_url(url) + title_key(title)).encode()).hexdigest()[:16]


def _text(value):
    return json.dumps(value) if isinstance(value, (list, tuple)) else value


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path); self.db.row_factory = sqlite3.Row
        self.db.executescript('CREATE TABLE IF NOT EXISTS articles(id TEXT PRIMARY KEY,source_id TEXT,title TEXT,url TEXT,canonical_url TEXT,summary TEXT,published TEXT,incident_status TEXT DEFAULT "reported_unverified",review_status TEXT DEFAULT "unreviewed"); CREATE TABLE IF NOT EXISTS classifications(article_id TEXT PRIMARY KEY,decision TEXT,evidence TEXT,error TEXT,created_at TEXT); CREATE TABLE IF NOT EXISTS collection_errors(url TEXT,msg TEXT,created_at TEXT);')
        for c in ('collected_at', 'incident_key', 'discovery_method', 'discovery_query', 'listing_url', 'observed_at', 'publisher', 'image_url', 'image_provenance', 'evidence_references', 'supporting_sources', 'source_url', 'location_region', 'location_district', 'location_label', *_INCIDENT_FIELDS):
            self._add_column('articles', c)
        self._add_column('classifications', 'reasons')
        self.db.commit()

    def _add_column(self, table, column):
        try: self.db.execute(f'ALTER TABLE {table} ADD COLUMN {column} TEXT')
        except sqlite3.OperationalError: pass

    def close(self): self.db.close()
    def source(self, name, url): return name

    def ingest(self, a, source_id=None, overwrite=False):
        """Insert an article, or merge a new sighting of a known URL into the stored row.

        review_status is never changed here: re-discovering an approved or blocked article keeps its review.
        Without overwrite only empty fields are filled; curated records pass overwrite=True so an edited
        curation file updates the stored metadata.
        """
        can = canonical_url(a.get('canonical_url') or a.get('url', '')); aid = a.get('id') or stable_id(can, a.get('title', ''))
        refs = a.get('evidence_references', [])
        cols = {'id': aid, 'source_id': source_id or a.get('source_id'), 'title': a.get('title', ''), 'url': a.get('url', ''), 'source_url': a.get('source_url') or a.get('url'), 'canonical_url': can, 'summary': a.get('summary', ''), 'published': a.get('published'), 'incident_status': a.get('incident_status', 'reported_unverified'), 'review_status': a.get('review_status', 'unreviewed'), 'collected_at': a.get('collected_at') or now(), 'incident_key': a.get('incident_key'), 'discovery_method': a.get('discovery_method') or a.get('method'), 'discovery_query': a.get('discovery_query') or a.get('query'), 'listing_url': a.get('listing_url'), 'observed_at': a.get('observed_at'), 'publisher': a.get('publisher'), 'image_url': a.get('image_url'), 'image_provenance': a.get('image_provenance'), 'evidence_references': _text(refs), 'supporting_sources': _text(a.get('supporting_sources', [])), 'location_region': a.get('location_region'), 'location_district': a.get('location_district'), 'location_label': a.get('location_label')}
        cols.update({k: a.get(k) for k in _INCIDENT_FIELDS})
        old = self.db.execute('SELECT * FROM articles WHERE canonical_url=?', (can,)).fetchone()
        if old:
            aid = old['id']
            for k in _FILLABLE:
                v = cols[k]
                if v is None or v == '' or v == '[]': continue
                if overwrite or old[k] in (None, '', '[]'):
                    if old[k] != v: self.db.execute(f'UPDATE articles SET {k}=? WHERE id=?', (v, aid))
        else:
            self.db.execute('INSERT INTO articles (%s) VALUES (%s)' % (','.join(cols), ','.join('?' * len(cols))), tuple(cols.values()))
        self.db.commit(); return aid

    def update_content(self, aid, title, summary):
        """Refresh publisher text, retaining the original URL, identity and first publication."""
        with self.db:
            changed = self.db.execute(
                "UPDATE articles SET title=?, summary=?, ai_fingerprint=NULL, ai_verdict=NULL "
                "WHERE id=? AND (title IS NOT ? OR summary IS NOT ?)",
                (title, summary, aid, title, summary))
        return bool(changed.rowcount)

    def classify(self, aid, decision, evidence=(), error=None, reasons=()):
        ev, rs = json.dumps(list(evidence)), json.dumps(list(reasons))
        old = self.db.execute('SELECT decision,evidence,error,reasons FROM classifications WHERE article_id=?', (aid,)).fetchone()
        if old and (old['decision'], old['evidence'], old['error'], old['reasons'] or '[]') == (decision, ev, error, rs):
            return False
        self.db.execute('INSERT OR REPLACE INTO classifications(article_id,decision,evidence,error,created_at,reasons) VALUES(?,?,?,?,?,?)', (aid, decision, ev, error, now(), rs)); self.db.commit()
        return True

    def set_fields(self, aid, **fields):
        unknown = set(fields) - _SETTABLE
        if unknown: raise ValueError(f'cannot set {sorted(unknown)}')
        row = self.db.execute('SELECT * FROM articles WHERE id=?', (aid,)).fetchone()
        if row is None: return False
        changed = {k: v for k, v in fields.items() if row[k] != v}
        for k, v in changed.items(): self.db.execute(f'UPDATE articles SET {k}=? WHERE id=?', (v, aid))
        if changed: self.db.commit()
        return bool(changed)

    def approve(self, aid, value=True): cur = self.db.execute('UPDATE articles SET review_status=? WHERE id=?', ('approved' if value else 'unreviewed', aid)); self.db.commit(); return cur.rowcount
    def reject(self, aid): return self.approve(aid, False)
    def collection_error(self, url, message): self.db.execute('INSERT INTO collection_errors VALUES(?,?,?)', (url, message, now())); self.db.commit()

    def rows(self, approved_only=False):
        q = 'SELECT a.*,c.decision,c.evidence class_evidence,c.error,c.reasons class_reasons FROM articles a LEFT JOIN classifications c ON c.article_id=a.id' + (' WHERE a.withdrawn IS NULL AND a.review_status IN ("approved","auto_approved")' if approved_only else '') + ' ORDER BY a.rowid'
        return [dict(r) for r in self.db.execute(q)]
