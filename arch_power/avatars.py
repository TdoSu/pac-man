"""Cache observed public profile photos; HTML only embeds local data URLs."""
import base64
import json
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode
from .db import now
from .identity import resolution
from .network import CollectionError,RequestBudget,RateLimit

ALLOWED_HOSTS={'avatars.githubusercontent.com','gitlab.com','gitlab.gnome.org',
               'gitlab.freedesktop.org','gitlab.archlinux.org','secure.gravatar.com','www.gravatar.com'}


def discover_avatars(db):
    """Read actual platform avatar_url fields from cached JSON; never guess from a person's name."""
    aliases={r['value']:r['person_id'] for r in db.execute("SELECT * FROM person_aliases WHERE namespace='github_id'")}
    found={}
    for row in db.execute("SELECT * FROM http_cache WHERE url LIKE 'https://api.github.com/%'"):
        try:root=json.loads(row['body'])
        except (ValueError,UnicodeDecodeError):continue
        pending=[root]
        while pending:
            item=pending.pop()
            if isinstance(item,list):pending.extend(item)
            elif isinstance(item,dict):
                if item.get('login') and str(item.get('id')) in aliases and item.get('avatar_url'):
                    url=item['avatar_url'];parsed=urlsplit(url)
                    if parsed.scheme=='https' and parsed.hostname in ALLOWED_HOSTS and not parsed.username and not parsed.password:
                        found[aliases[str(item['id'])]]=(url,row['source_id'])
                pending.extend(v for v in item.values() if isinstance(v,(list,dict)))
    with db:
        db.executemany('INSERT OR REPLACE INTO avatar_candidates VALUES(?,?,?)',[(pid,url,sid) for pid,(url,sid) in found.items()])
    return len(found)


def image_type(body):
    if body.startswith(b'\x89PNG\r\n\x1a\n'):return 'image/png'
    if body.startswith(b'\xff\xd8\xff'):return 'image/jpeg'
    if body.startswith((b'GIF87a',b'GIF89a')):return 'image/gif'
    if body.startswith(b'RIFF') and body[8:12]==b'WEBP':return 'image/webp'
    raise CollectionError('unsupported profile image format; SVG/HTML are not embedded')


def collect_avatars(db,client,analysis,limit=30,progress=lambda message:None):
    discover_avatars(db)
    priorities={};people=analysis.get('people_analysis',{})
    weights=analysis['config']['weights']
    for variants in people.get('boards',{}).values():
        for row in variants.get(people.get('default_allocation','commits'),{}).get('rows',[]):
            if str(row['id']).isdigit():
                priorities[int(row['id'])]=max(priorities.get(int(row['id']),0),sum(row['metric_mass'][k]*weights[k] for k in weights))
    canonical=resolution(db)
    candidates=sorted(db.execute('SELECT * FROM avatar_candidates'),key=lambda r:-priorities.get(canonical.get(r['person_id'],r['person_id']),0))
    collected=0;errors=[]
    for row in candidates[:limit]:
        parsed=urlsplit(row['url'])
        query=dict(parse_qsl(parsed.query));query['s']='64'
        url=urlunsplit((parsed.scheme,parsed.netloc,parsed.path,urlencode(query),''))
        try:
            body,_,sid=client.get(url)
            if len(body)>256_000:raise CollectionError('profile image exceeds 256 KB limit')
            mime=image_type(body)
            with db:
                db.execute('INSERT OR REPLACE INTO person_avatars VALUES(?,?,?,?,?,?)',
                    (row['person_id'],url,sid,mime,body,db.execute('SELECT collected_at FROM data_sources WHERE id=?',(sid,)).fetchone()[0]))
            collected+=1;progress(f'Avatars {collected}/{min(limit,len(candidates))}')
        except (RequestBudget,RateLimit) as exc:
            errors.append(str(exc));break
        except CollectionError as exc:errors.append(str(exc))
    return dict(avatar_candidates=len(candidates),avatars_cached=collected,network_requests=client.requests,errors=errors)


def avatar_payload(db):
    canonical=resolution(db);result={}
    for row in db.execute('SELECT * FROM person_avatars ORDER BY person_id'):
        pid=str(canonical.get(row['person_id'],row['person_id']))
        result.setdefault(pid,dict(data='data:'+row['mime_type']+';base64,'+base64.b64encode(row['image_bytes']).decode(),
                                  source=row['url'],collected_at=row['collected_at']))
    return result
