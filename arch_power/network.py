"""GET-only public metadata client with persistent page cache and request accounting."""
import hashlib
import json
import os
import http.client
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit,parse_qsl
from .db import now


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        redirected=super().redirect_request(req,fp,code,msg,headers,newurl)
        if redirected and urlsplit(req.full_url).hostname != urlsplit(newurl).hostname:
            for key in list(redirected.headers):
                if key.lower() in ('authorization','private-token'):
                    del redirected.headers[key]
        return redirected


class CollectionError(RuntimeError):
    pass


class RateLimit(CollectionError):
    pass


class RequestBudget(CollectionError):
    pass


class Client:
    def __init__(self, db, *, offline=False, refresh=False, timeout=15, retries=2,
                 interval=1.05, max_requests=200, opener=None, sleeper=time.sleep):
        self.db, self.offline, self.refresh = db, offline, refresh
        self.timeout, self.retries, self.interval = timeout, retries, interval
        self.max_requests, self.requests = max_requests, 0
        self.opener, self.sleeper = opener or urllib.request.build_opener(SafeRedirect()).open, sleeper
        self.last_request = {}

    def get(self, url):
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.username or parsed.password:
            raise CollectionError('only public HTTPS metadata URLs are supported')
        if any(key.casefold() in ('token','access_token','private_token','authorization') for key,value in parse_qsl(parsed.query)):
            raise CollectionError('tokens must be configured through environment variables, never URL parameters')
        cached = self.db.execute('SELECT * FROM http_cache WHERE url=?', (url,)).fetchone()
        fresh = cached and (datetime.now(timezone.utc) - datetime.fromisoformat(cached['validated_at'])).total_seconds() < 86400
        if cached and (self.offline or (fresh and not self.refresh)):
            return bytes(cached['body']), json.loads(cached['headers_json']), cached['source_id']
        if self.offline:
            raise CollectionError(f'offline cache miss: {url}')
        headers = {'User-Agent': 'arch-power/0.2 (read-only public metadata)', 'Accept':'application/json'}
        if parsed.hostname == 'api.github.com':
            token=os.environ.get('ARCH_POWER_GITHUB_TOKEN') or os.environ.get('GITHUB_TOKEN')
            if token:
                headers['Authorization']='Bearer '+token
        gitlab_host=os.environ.get('ARCH_POWER_GITLAB_TOKEN_HOST','gitlab.com')
        if parsed.hostname == gitlab_host:
            token=os.environ.get('ARCH_POWER_GITLAB_TOKEN') or os.environ.get('GITLAB_TOKEN')
            if token:
                headers['PRIVATE-TOKEN']=token
        if cached:
            etag = json.loads(cached['headers_json']).get('etag')
            if etag:
                headers['If-None-Match'] = etag
        for attempt in range(self.retries + 1):
            if self.requests >= self.max_requests:
                raise RequestBudget(f'request budget reached ({self.max_requests}); rerun to resume cached pages')
            delay = self.interval - (time.monotonic() - self.last_request.get(parsed.hostname, 0))
            if delay > 0:
                self.sleeper(delay)
            self.requests += 1
            self.last_request[parsed.hostname] = time.monotonic()
            try:
                request = urllib.request.Request(url, headers=headers, method='GET')
                with self.opener(request, timeout=self.timeout) as response:
                    body = response.read(20_000_001)
                    if len(body) > 20_000_000:
                        raise CollectionError('metadata response exceeds 20 MB limit')
                    response_headers = {k.lower():v for k,v in response.headers.items() if k.lower() not in ('set-cookie','authorization','private-token')}
                    status = response.status
                timestamp = now()
                with self.db:
                    sid = self.db.execute('INSERT INTO data_sources(kind,location,collected_at,metadata_json) VALUES(?,?,?,?)',
                        ('public_http',url,timestamp,json.dumps(dict(status=status,headers=response_headers,
                        sha256=hashlib.sha256(body).hexdigest())))).lastrowid
                    self.db.execute('INSERT INTO raw_documents VALUES(?,?,?)',(sid,body,json.dumps(response_headers)))
                    self.db.execute('INSERT OR REPLACE INTO http_cache VALUES(?,?,?,?,?)',
                        (url,sid,body,json.dumps(response_headers),timestamp))
                    self.db.execute('INSERT INTO network_requests(url,attempted_at,status) VALUES(?,?,?)',(url,timestamp,status))
                return body, response_headers, sid
            except urllib.error.HTTPError as exc:
                if exc.code == 304 and cached:
                    with self.db:
                        self.db.execute('UPDATE http_cache SET validated_at=? WHERE url=?',(now(),url))
                        self.db.execute('INSERT INTO network_requests(url,attempted_at,status) VALUES(?,?,?)',(url,now(),304))
                    return bytes(cached['body']), json.loads(cached['headers_json']), cached['source_id']
                self._failure(url,exc.code,str(exc))
                if exc.code == 429 or (exc.code == 403 and (exc.headers.get('X-RateLimit-Remaining') == '0' or exc.headers.get('Retry-After'))):
                    raise RateLimit(f'{url}: HTTP {exc.code}; retry after server rate-limit reset') from exc
                if exc.code < 500 or attempt == self.retries:
                    raise CollectionError(f'{url}: HTTP {exc.code}') from exc
            except (OSError, TimeoutError, http.client.HTTPException) as exc:
                self._failure(url,None,str(exc))
                if attempt == self.retries:
                    raise CollectionError(f'{url}: {exc}') from exc
            self.sleeper(min(2 ** attempt, 4))
        raise AssertionError('unreachable')

    def _failure(self,url,status,error):
        with self.db:
            self.db.execute('INSERT INTO network_requests(url,attempted_at,status,error) VALUES(?,?,?,?)',
                            (url,now(),status,error))

    def json(self,url):
        body, headers, sid = self.get(url)
        try:
            if not body:
                source=self.db.execute('SELECT metadata_json FROM data_sources WHERE id=?',(sid,)).fetchone()
                if source and json.loads(source[0]).get('status')==204:
                    return [],headers,sid
            data = json.loads(body)
        except (ValueError,UnicodeDecodeError) as exc:
            # A bot challenge is never accepted as package/contributor data.
            self._failure(url,None,'invalid JSON response')
            with self.db:
                self.db.execute('DELETE FROM http_cache WHERE url=?',(url,))
            raise CollectionError(f'invalid JSON at {url}') from exc
        return data, headers, sid
