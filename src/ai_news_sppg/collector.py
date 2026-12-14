import base64, binascii, hashlib, html, re, time
from html.entities import html5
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
    raw=url or ''
    # Never turn a malformed URL or an authority containing credentials into
    # an apparently valid, allowlisted publisher link during normalization.
    if re.search(r'[\x00-\x20\x7f\\]', raw): return raw
    try:
        p=urlsplit(raw); host=(p.hostname or '').lower(); netloc=f'[{host}]' if ':' in host else host
        if '@' in p.netloc or p.netloc.endswith(':'): return raw
        try: port=p.port
        except ValueError: return raw
        if port is not None and not ((p.scheme.lower()=='http' and port==80) or (p.scheme.lower()=='https' and port==443)): netloc += ':'+str(port)
        path=re.sub(r'/amp/?$','/',p.path or '/')
        query=urlencode([(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not (k.lower().startswith('utm_') or k.lower() in DROP_PARAMS)])
        return urlunsplit((p.scheme.lower(),netloc,path.rstrip('/') or '/',query,''))
    except ValueError: return raw

def _legacy_google_url(path):
    """Old Google News items embedded a length-delimited URL. New opaque IDs do not."""
    match = re.fullmatch(r"/(?:rss/)?articles/([A-Za-z0-9_-]{6,8192})", path)
    if not match:
        return None
    try:
        data = base64.urlsafe_b64decode(match[1] + "===")
        if not data.startswith(b"\x08\x13\x22") or len(data) < 5:
            return None
        length, start = data[3], 4
        if length >= 128:
            if data[4] >= 128:
                return None
            length, start = (length & 127) + (data[4] << 7), 5
        if start + length <= len(data):
            return data[start:start + length].decode("utf-8")
    except (binascii.Error, UnicodeError):
        pass
    return None


def unwrap_link(url):
    """Only use explicit URL targets from recognized wrappers. Never follow a redirect."""
    try:
        p = urlsplit(url or "")
        if p.scheme not in ("https", "http") or p.username is not None:
            return url
        bing = p.hostname in ("bing.com", "www.bing.com") and p.path.lower() == "/news/apiclick.aspx"
        google = p.hostname == "news.google.com"
        if not (bing or google):
            return url
        targets = [value for key, value in parse_qsl(p.query) if key == "url"]
        if google:
            embedded = _legacy_google_url(p.path)
            if embedded and embedded.startswith("https://"):
                targets.append(embedded)
        if len(set(targets)) == 1:
            target = urlsplit(targets[0])
            if target.scheme in {"https", "http"} and target.hostname:
                return targets[0]
    except ValueError:
        pass
    return url


def _item_url(item, link):
    # A Google <source url> is the publisher's home page. Do not use it
    # or guess a slug from the headline. Conflicting targets fail closed.
    try:
        target = unwrap_link(link)
        if urlsplit(link).hostname != "news.google.com":
            return canonical_url(target)
        candidates = [target] if target != link else []
        for node in item:
            tag = node.tag.rsplit("}", 1)[-1].lower()
            if tag == "origlink" or (tag == "guid" and node.get("isPermaLink", "true").lower() == "true"):
                candidates.append((node.text or "").strip())
            elif tag == "link" and node.get("rel") in ("canonical", "alternate"):
                candidates.append(node.get("href", ""))
        direct = {canonical_url(value) for value in candidates
                  if urlsplit(value).scheme == "https" and urlsplit(value).hostname not in (None, "news.google.com")}
        if len(direct) == 1:
            return direct.pop()
    except ValueError:
        pass
    return canonical_url(link)


def stable_id(url): return hashlib.sha256(canonical_url(url).encode()).hexdigest()[:16]
def _clean(s): return re.sub(r'\s+',' ',html.unescape(re.sub(r'<[^>]+>',' ',s or ''))).strip()[:1000]
def _date(s):
    try: return parsedate_to_datetime(s).astimezone(timezone.utc).isoformat()
    except Exception:
        try: return datetime.fromisoformat(s.replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
        except Exception: return None
# Feeds in the wild break a strict XML parser in a few recurring ways. A feed that fails to parse is repaired once
# (see _repair_xml) and parsed again; a feed that parses is never touched.
_HTML_START=re.compile(rb'(?:\xef\xbb\xbf)?\s*<(?:!doctype\s+html|html)(?![a-z0-9])',re.I)
_XML_ENCODING=re.compile(rb'(?:\xef\xbb\xbf)?\s*<\?xml[^>]*?encoding\s*=\s*["\']([A-Za-z][A-Za-z0-9._-]*)["\']')
_XML_INVALID=re.compile('[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]')
# "&", with the reference it starts if there is one. Lengths are bounded (the longest HTML entity name has 31 letters).
# XML writes hexadecimal references with a small "x" only, so "&#X41;" starts none.
_AMPERSAND=re.compile(r'&(?:(#[0-9]{1,8}|#x[0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{0,31});)?')
_XML_ENTITIES=frozenset({'amp','lt','gt','quot','apos'})
def _is_html(payload):
    head=payload[:512]
    if isinstance(head,str): head=head.lstrip('﻿').encode('utf-8','replace')
    return bool(_HTML_START.match(head))
def _decode(payload):
    """Text of a feed that the parser rejected. The bytes decide, not the XML declaration: Tribun Jabar declares
    US-ASCII and sends UTF-8, which fails on the first non-ASCII character of any item."""
    if isinstance(payload,str): return payload
    for bom,codec in ((b'\xef\xbb\xbf','utf-8-sig'),(b'\xff\xfe','utf-16'),(b'\xfe\xff','utf-16')):
        if payload.startswith(bom):
            try: return payload.decode(codec)
            except UnicodeDecodeError: break
    try: return payload.decode('utf-8')
    except UnicodeDecodeError: pass
    declared=_XML_ENCODING.match(payload[:256])
    try: return payload.decode(declared.group(1).decode('ascii')) if declared else payload.decode('utf-8','replace')
    except (LookupError,UnicodeDecodeError): return payload.decode('utf-8','replace')
def _xml_char(code): return code in (9,10,13) or 0x20<=code<=0xD7FF or 0xE000<=code<=0xFFFD or 0x10000<=code<=0x10FFFF
def _reference(match):
    """Keep a reference XML itself defines, write an HTML entity as numbers, and escape every other "&"."""
    name=match.group(1)
    if name is None: return '&amp;'
    if name[0]=='#':
        code=int(name[2:],16) if name[1]=='x' else int(name[1:])
        return match.group(0) if _xml_char(code) else '&amp;'+match.group(0)[1:]
    if name in _XML_ENTITIES: return match.group(0)
    text=html5.get(name+';')
    return ''.join(f'&#{ord(c)};' for c in text) if text else '&amp;'+match.group(0)[1:]
def _repair_xml(payload):
    """The feed as text, with the usual defects removed: characters XML 1.0 does not allow are dropped, HTML entities
    such as &nbsp; become numeric references, and an "&" that starts no valid reference becomes &amp;. CDATA sections
    keep their "&" as written. Parsing text instead of bytes also overrides a wrong encoding declaration."""
    text=_XML_INVALID.sub('',_decode(payload)); out=[]; pos=0
    while True:     # one pass with str.find: linear even for a hostile response full of unterminated CDATA starts
        start=text.find('<![CDATA[',pos); end=text.find(']]>',start+9) if start>=0 else -1
        if end<0: out.append(_AMPERSAND.sub(_reference,text[pos:])); break
        out.append(_AMPERSAND.sub(_reference,text[pos:start])); out.append(text[start:end+3]); pos=end+3
    return ''.join(out)
def _parse_xml(payload, content_type=''):
    if _is_html(payload): raise ValueError('respons HTML, bukan RSS'+(f' (content-type: {content_type})' if content_type else ''))
    try: return ET.fromstring(payload)
    except ET.ParseError as strict:
        try: return ET.fromstring(_repair_xml(payload))
        except ET.ParseError: raise strict from None
def _content_type(response):
    try: return re.sub(r'[^\x20-\x7e]','',response.headers.get('Content-Type') or '').strip()[:80]
    except AttributeError: return ''
def parse_feed(payload, source='', publisher='', content_type='', *, keep_revisions=False):
    out=[]
    seen=set()
    root=_parse_xml(payload,content_type)
    for item in root.findall('.//item')+root.findall('.//{*}entry'):
        def val(n):
            x=item.find(n)
            if x is None: x=item.find('{*}'+n)
            return '' if x is None else (x.text or '')
        link=val('link')
        if not link:
            x=item.find('{*}link'); link=x.attrib.get('href','') if x is not None else ''
        can=_item_url(item, link.strip())
        # The monitor needs every version of an article to give corrections priority.
        key = (can, val('title'), val('description') or val('summary'),
               val('pubDate') or val('published') or val('updated')) if keep_revisions else can
        if can and key not in seen:
            seen.add(key)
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
def collect(url, source='', fetch=urlopen, timeout=10, retries=2, max_bytes=2_000_000, backoff=.25, publisher='', sleep=time.sleep, *, keep_revisions=False):
    errors=[]
    for attempt in range(retries+1):
        try:
            response=fetch(Request(url,headers={'User-Agent':USER_AGENT,'Accept':'application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5'}),timeout=timeout)
            payload=response.read(max_bytes+1)
            if len(payload)>max_bytes: raise ValueError('response exceeds size cap')
            return parse_feed(payload,source,publisher,_content_type(response),keep_revisions=keep_revisions),errors
        except Exception as exc:
            errors.append(str(exc)[:240])
            if attempt<retries: sleep(backoff*2**attempt)
    return [],errors
