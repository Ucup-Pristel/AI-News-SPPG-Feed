import hashlib,json,re,sqlite3
from datetime import datetime,timezone
from .collector import canonical_url
def now(): return datetime.now(timezone.utc).isoformat()
def title_key(v): return re.sub(r'\W+',' ',(v or '').casefold()).strip()
def stable_id(url,title=''): return hashlib.sha256((canonical_url(url)+title_key(title)).encode()).hexdigest()[:16]
class Store:
 def __init__(self,path):
  self.db=sqlite3.connect(path); self.db.row_factory=sqlite3.Row
  self.db.executescript('CREATE TABLE IF NOT EXISTS articles(id TEXT PRIMARY KEY,source_id TEXT,title TEXT,url TEXT,canonical_url TEXT,summary TEXT,published TEXT,incident_status TEXT DEFAULT "reported_unverified",review_status TEXT DEFAULT "unreviewed"); CREATE TABLE IF NOT EXISTS classifications(article_id TEXT PRIMARY KEY,decision TEXT,evidence TEXT,error TEXT,created_at TEXT); CREATE TABLE IF NOT EXISTS collection_errors(url TEXT,msg TEXT,created_at TEXT);')
  for c in ('collected_at','incident_key','discovery_method','discovery_query','listing_url','observed_at','publisher','image_url','image_provenance','evidence_references','supporting_sources','source_url'):
   try:self.db.execute(f'ALTER TABLE articles ADD COLUMN {c} TEXT')
   except sqlite3.OperationalError:pass
  self.db.commit()
 def close(self): self.db.close()
 def source(self,name,url): return name
 def ingest(self,a,source_id=None):
  can=canonical_url(a.get('canonical_url') or a.get('url','')); aid=a.get('id') or stable_id(can,a.get('title',''))
  refs=a.get('evidence_references',[])
  cols={'id':aid,'source_id':source_id or a.get('source_id'),'title':a.get('title',''),'url':a.get('url',''),'source_url':a.get('source_url') or a.get('url'),'canonical_url':can,'summary':a.get('summary',''),'published':a.get('published'),'incident_status':a.get('incident_status','reported_unverified'),'review_status':a.get('review_status','unreviewed'),'collected_at':a.get('collected_at') or now(),'incident_key':a.get('incident_key'),'discovery_method':a.get('discovery_method') or a.get('method'),'discovery_query':a.get('discovery_query') or a.get('query'),'listing_url':a.get('listing_url'),'observed_at':a.get('observed_at'),'publisher':a.get('publisher'),'image_url':a.get('image_url'),'image_provenance':a.get('image_provenance'),'evidence_references':json.dumps(refs) if isinstance(refs,list) else refs,'supporting_sources':json.dumps(a.get('supporting_sources',[])) if isinstance(a.get('supporting_sources'),list) else a.get('supporting_sources')}
  old=self.db.execute('SELECT id FROM articles WHERE canonical_url=?',(can,)).fetchone(); aid=old['id'] if old else aid
  if old:
   for k,v in cols.items():
    if k!='id' and v is not None:self.db.execute(f'UPDATE articles SET {k}=COALESCE(?,{k}) WHERE id=?',(v,aid))
  else:self.db.execute('INSERT INTO articles (%s) VALUES (%s)'%(','.join(cols),','.join('?'*len(cols))),tuple(cols.values()))
  self.db.commit(); return aid
 def classify(self,aid,decision,evidence=(),error=None): self.db.execute('INSERT OR REPLACE INTO classifications VALUES(?,?,?,?,?)',(aid,decision,json.dumps(list(evidence)),error,now())); self.db.commit()
 def approve(self,aid,value=True): cur=self.db.execute('UPDATE articles SET review_status=? WHERE id=?',('approved' if value else 'unreviewed',aid)); self.db.commit(); return cur.rowcount
 def reject(self,aid): return self.approve(aid,False)
 def collection_error(self,url,message): self.db.execute('INSERT INTO collection_errors VALUES(?,?,?)',(url,message,now())); self.db.commit()
 def rows(self,approved_only=False):
  q='SELECT a.*,c.decision,c.evidence class_evidence,c.error FROM articles a LEFT JOIN classifications c ON c.article_id=a.id'+(' WHERE a.review_status="approved"' if approved_only else '')
  return [dict(r) for r in self.db.execute(q)]
