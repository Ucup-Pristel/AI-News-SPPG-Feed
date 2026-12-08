import hashlib, re, time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET
from urllib.request import Request, urlopen
from .models import Article
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.parse import urlparse
def canonical_url(url):
    raw=(url or '').strip()
    try:
        p=urlsplit(raw); host=(p.hostname or '').lower(); netloc=f'[{host}]' if ':' in host else host
        try: port=p.port
        except ValueError: return raw
        if port and not ((p.scheme.lower()=='http' and port==80) or (p.scheme.lower()=='https' and port==443)): netloc += ':'+str(port)
        path=re.sub(r'/amp/?$','/',p.path or '/')
        query=urlencode([(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not (k.lower().startswith('utm_') or k.lower() in {'fbclid','gclid','ref','source'})])
        return urlunsplit((p.scheme.lower(),netloc,path.rstrip('/') or '/',query,''))
    except ValueError: return raw
def stable_id(url): return hashlib.sha256(canonical_url(url).encode()).hexdigest()[:16]
def _clean(s): return re.sub(r'\s+',' ',re.sub(r'<[^>]+>',' ',s or '')).strip()[:1000]
def _date(s):
    try: return parsedate_to_datetime(s).astimezone(timezone.utc).isoformat()
    except Exception:
        try: return datetime.fromisoformat(s.replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
        except Exception: return None
def parse_feed(payload, source=''):
    out=[]
    for item in ET.fromstring(payload).findall('.//item')+ET.fromstring(payload).findall('.//{*}entry'):
        def val(n):
            x=item.find(n)
            if x is None: x=item.find('{*}'+n)
            return '' if x is None else (x.text or '')
        link=val('link')
        if not link:
            x=item.find('{*}link'); link=x.attrib.get('href','') if x is not None else ''
        can=canonical_url(link)
        if link and not any(a.stable_id==stable_id(can) for a in out):
            d=_date(val('pubDate') or val('published') or val('updated'))
            image = None
            for tag in ('{*}thumbnail','{*}content'):
                x=item.find(tag)
                if x is not None and tag == '{*}content':
                    media_type=(x.attrib.get('type') or x.attrib.get('medium') or '').lower()
                    if media_type and not media_type.startswith('image/') and media_type != 'image': continue
                u=x.attrib.get('url','') if x is not None else ''
                if u and urlsplit(u).scheme.lower() in {'http','https'}: image=u; break
            if image is None:
                for x in item.findall('.//{*}enclosure'):
                    if x.attrib.get('type','').lower().startswith('image/'):
                        u=x.attrib.get('url','')
                        if urlsplit(u).scheme.lower() in {'http','https'}: image=u; break
            out.append(Article(_clean(val('title')),can,_clean(val('description') or val('summary')),datetime.fromisoformat(d) if d else None,source,stable_id(can),image,'rss_media' if image else None))
    return out
def collect(url, source='', fetch=urlopen, timeout=10, retries=2, max_bytes=2_000_000, backoff=.25):
    errors=[]
    for attempt in range(retries+1):
        try: return parse_feed(fetch(Request(url,headers={'User-Agent':'AI-News-SPPG/0.1'}),timeout=timeout).read(max_bytes+1),source),errors
        except Exception as exc:
            errors.append(str(exc))
            if attempt<retries: time.sleep(backoff*2**attempt)
    return [],errors
