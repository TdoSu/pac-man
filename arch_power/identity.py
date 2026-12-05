"""Non-destructive identity resolution. Original aliases/observations remain intact."""
import json
import re
from pathlib import Path
from .db import now
from .people_store import person


def split_alias(value):
    namespace,sep,identity=value.partition(':')
    if not sep or not namespace or not identity:
        raise ValueError('identity must use namespace:value (e.g. github_id:123)')
    return namespace,identity


def resolution(db):
    aliases={(r['namespace'],r['value']):r['person_id'] for r in db.execute('SELECT * FROM person_aliases')}
    edges={}
    for row in db.execute('SELECT * FROM identity_mappings WHERE active=1 ORDER BY id'):
        a=aliases.get((row['alias_namespace'],row['alias_value']))
        b=aliases.get((row['canonical_namespace'],row['canonical_value']))
        if a and b and a!=b:
            edges[a]=b
    result={}
    for pid in {r[0] for r in db.execute('SELECT id FROM people')}:
        seen=set();current=pid
        while current in edges:
            if current in seen:
                raise ValueError('identity mapping cycle; revoke the conflicting mapping')
            seen.add(current);current=edges[current]
        result[pid]=current
    return result


def add_mappings(db,mappings,source_id):
    ids=[]
    with db:
        for item in mappings:
            canonical=split_alias(item['canonical'])
            if not db.execute('SELECT 1 FROM person_aliases WHERE namespace=? AND value=?',canonical).fetchone():
                person(db,*canonical,item.get('name') or item['canonical'],None,source_id)
            for alias in item.get('aliases',[]):
                namespace,value=split_alias(alias)
                if (namespace,value)==canonical:
                    continue
                if not db.execute('SELECT 1 FROM person_aliases WHERE namespace=? AND value=?',(namespace,value)).fetchone():
                    person(db,namespace,value,alias,None,source_id)
                # Keep history; repeating the same active map is idempotent.
                prior=db.execute('SELECT id FROM identity_mappings WHERE alias_namespace=? AND alias_value=? AND canonical_namespace=? AND canonical_value=? AND active=1',
                    (namespace,value,*canonical)).fetchone()
                if prior:
                    ids.append(prior[0]);continue
                db.execute('UPDATE identity_mappings SET active=0,revoked_at=? WHERE alias_namespace=? AND alias_value=? AND active=1',
                           (now(),namespace,value))
                ids.append(db.execute('INSERT INTO identity_mappings(alias_namespace,alias_value,canonical_namespace,canonical_value,source_id,created_at) VALUES(?,?,?,?,?,?)',
                    (namespace,value,*canonical,source_id,now())).lastrowid)
        resolution(db)  # Reject cycles atomically.
    return ids


def revoke(db,mapping_id):
    with db:
        changed=db.execute('UPDATE identity_mappings SET active=0,revoked_at=? WHERE id=? AND active=1',(now(),mapping_id)).rowcount
    if not changed:
        raise ValueError('active identity mapping not found')


def import_mailmap(db,path,source_id):
    mappings=[]
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        emails=re.findall(r'<([^<>\s]+@[^<>\s]+)>',line)
        if len(emails)>=2 and emails[0].casefold()!=emails[-1].casefold():
            mappings.append(dict(canonical='git_email:'+emails[0].casefold(),
                                 aliases=['git_email:'+emails[-1].casefold()],name=line.split('<',1)[0].strip()))
    # Name-only mailmap entries do not establish a global identity link.
    return add_mappings(db,mappings,source_id)
