import hashlib, html, re, time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET
from urllib.request import Request, urlopen
from .models import Article
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
USER_AGENT = 'Mozilla/5.0 (compatible; AI-News-SPPG/0.2; +https://github.com/Ucup-Pristel/AI-News-SPPG-Feed)'
# Query parameters that never identify an article: tracking, and pagination/one-page views of the same article
# (?page=2, ?single=1). Everything else stays, e.g. WordPress article ids (?p=123).
DROP_PARAMS = frozenset({'fbclid', 'gclid', 'ref', 'source', 'page', 'single'})
def canonical_url(url):
    raw=(url or '').strip()
    try:
        p=urlsplit(raw); host=(p.hostname or '').lower(); netloc=f'[{host}]' if ':' in host else host
        try: port=p.port
        except ValueError: return raw
        if port and not ((p.scheme.lower()=='http' and port==80) or (p.scheme.lower()=='https' and port==443)): netloc += ':'+str(port)
        path=re.sub(r'/amp/?$','/',p.path or '/')
        query=urlencode([(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not (k.lower().startswith('utm_') or k.lower() in DROP_PARAMS)])
        return urlunsplit((p.scheme.lower(),netloc,path.rstrip('/') or '/',query,''))
    except ValueError: return raw
def unwrap_link(url):
    """Return the publisher URL behind a Bing News click-tracking link (apiclick.aspx?url=...)."""
    try:
        p=urlsplit((url or '').strip())
        if (p.hostname or '').lower().endswith('bing.com') and p.path.lower().endswith('/apiclick.aspx'):
            target=dict(parse_qsl(p.query)).get('url','')
            if urlsplit(target).scheme.lower() in {'http','https'} and urlsplit(target).hostname: return target
    except ValueError: pass
    return url
def stable_id(url): return hashlib.sha256(canonical_url(url).encode()).hexdigest()[:16]
def _clean(s): return re.sub(r'\s+',' ',html.unescape(re.sub(r'<[^>]+>',' ',s or ''))).strip()[:1000]
def _date(s):
    try: return parsedate_to_datetime(s).astimezone(timezone.utc).isoformat()
    except Exception:
        try: return datetime.fromisoformat(s.replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
        except Exception: return None
def parse_feed(payload, source='', publisher=''):
    out=[]
    root=ET.fromstring(payload)
    for item in root.findall('.//item')+root.findall('.//{*}entry'):
        def val(n):
            x=item.find(n)
            if x is None: x=item.find('{*}'+n)
            return '' if x is None else (x.text or '')
        link=val('link')
        if not link:
            x=item.find('{*}link'); link=x.attrib.get('href','') if x is not None else ''
        can=canonical_url(unwrap_link(link))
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
            # Aggregator items name the real publisher (Bing: News:Source, RSS 2.0: <source>).
            item_publisher=_clean(val('Source') or val('source'))[:120]
            out.append(Article(_clean(val('title')),can,_clean(val('description') or val('summary')),datetime.fromisoformat(d) if d else None,source,stable_id(can),image,'rss_media' if image else None,item_publisher or publisher))
    return out
def collect(url, source='', fetch=urlopen, timeout=10, retries=2, max_bytes=2_000_000, backoff=.25, publisher='', sleep=time.sleep):
    errors=[]
    for attempt in range(retries+1):
        try:
            payload=fetch(Request(url,headers={'User-Agent':USER_AGENT,'Accept':'application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5'}),timeout=timeout).read(max_bytes+1)
            if len(payload)>max_bytes: raise ValueError('response exceeds size cap')
            return parse_feed(payload,source,publisher),errors
        except Exception as exc:
            errors.append(str(exc)[:240])
            if attempt<retries: sleep(backoff*2**attempt)
    return [],errors
