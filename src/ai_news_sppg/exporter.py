import json, os, tempfile
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

def _public_image(r):
    u=r.get('image_url')
    p=urlparse(str(u or ''))
    return u if r.get('image_provenance') == 'rss_media' and p.scheme in {'http','https'} and p.netloc else None

def _eligible(r):
    hosts = [
        (urlparse(str(r.get(k) or '')).hostname or '').lower()
        for k in ('url', 'canonical_url', 'source_url')
    ]
    t=' '.join(str(r.get(k) or '') for k in ('title','summary','source_id','source_url')).lower()
    return not any(h.endswith('.invalid') for h in hosts) and not any(x in t for x in ('fixture','test-only','test only'))
def _utc(value):
    if value is None: return datetime.now(timezone.utc)
    if not isinstance(value,datetime): raise ValueError('datetime required')
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
def rolling_rows(store,now=None,days=365,allowed=None):
    if not isinstance(days,int) or isinstance(days,bool) or days<=0: raise ValueError('days must be positive integer')
    now=_utc(now); cutoff=now-timedelta(days=days); chosen={}
    for r in store.rows(approved_only=True):
        if r.get('decision')!='relevant' or not isinstance(r.get('published'),str) or not _eligible(r): continue
        if allowed is not None and not allowed(r): continue
        try: d=datetime.fromisoformat(r['published'].replace('Z','+00:00')); d=d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError: continue
        if not cutoff<=d<=now: continue
        key=('incident_key',r['incident_key']) if r.get('incident_key') else ('article',r['id'])
        if key not in chosen or d>chosen[key][0]: chosen[key]=(d,r)
    return [r for _,r in sorted(chosen.values(),key=lambda x:x[0],reverse=True)][:5]
def export(store,path,internal=False,top5=False,now=None,days=365):
    rows=rolling_rows(store,now,days) if top5 else store.rows(approved_only=not internal)
    if not internal and not top5: rows=[r for r in rows if _eligible(r)]
    approved=store.rows(approved_only=True) if top5 else []
    keys=('id','title','publisher','published','url','source_url','image_url','incident_status','sppg_candidate','sppg_candidate_id','latitude','longitude','incident_key'); articles=[]
    for r in rows:
        evidence=r.get('class_evidence') or r.get('evidence_references')
        if isinstance(evidence,str):
            try: evidence=json.loads(evidence)
            except json.JSONDecodeError: pass
        supports=r.get('supporting_sources',[])
        if top5:
            seen=set(); supports=[]; candidates=[o for o in approved if o.get('incident_key')==r.get('incident_key') and o.get('id')!=r.get('id') and o.get('decision')=='relevant' and _eligible(o)]
            candidates.sort(key=lambda x:str(x.get('published') or ''),reverse=True)
            for o in candidates:
                u=o.get('source_url') or o.get('url')
                if u and u not in seen: seen.add(u); supports.append({'url':u,'publisher':o.get('publisher'),'published':o.get('published')})
        item={k:r.get(k) for k in keys}; item['image_url']=_public_image(r); item.update(evidence=evidence,supporting_sources=supports,sppg_candidate_id=r.get('sppg_candidate_id')); articles.append(item)
    payload={'schema_version':'1.0','generated_at':_utc(now).isoformat(),'articles':articles}; fd,tmp=tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)),text=True)
    with os.fdopen(fd,'w') as f: json.dump(payload,f)
    os.replace(tmp,path)
