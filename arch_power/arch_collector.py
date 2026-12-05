"""Current Arch maintainers from public Archweb; local versions are never changed."""
import json
import re
from urllib.parse import quote
from .network import CollectionError,RateLimit,RequestBudget
from .db import now
from .people_store import person, source_info

CATALOGUE = 'https://archlinux.org/api/v1/packages/search/'


def collect_arch(db, packages, snapshot_id, client, progress=lambda message:None):
    wanted={(p.name,p.repository,p.arch):p for p in packages if p.origin=='official_match'}
    matches={}
    page,total=1,1
    while page<=total:
        url=f'{CATALOGUE}?page={page}'
        data,_,sid=client.json(url)
        if not isinstance(data,dict) or not isinstance(data.get('results'),list) or not data.get('valid'):
            raise CollectionError('unexpected Archweb catalogue schema')
        total=int(data['num_pages'])
        if not 1<=total<=1000 or data.get('page')!=page:
            raise CollectionError('invalid Archweb pagination')
        for remote in data['results']:
            key=(remote.get('pkgname'),remote.get('repo'),remote.get('arch'))
            if key in wanted:
                matches[key]=(remote,sid)
        progress(f'Arch catalogue {page}/{total}; matched {len(matches)}/{len(wanted)}')
        page+=1
    # Apply only after the complete public catalogue was collected. Failed runs keep old evidence.
    with db:
        db.execute("DELETE FROM person_packages WHERE snapshot_id=? AND role='arch_maintainer'",(snapshot_id,))
        db.execute('DELETE FROM remote_packages WHERE snapshot_id=?',(snapshot_id,))
        for key,(remote,sid) in matches.items():
            p=wanted[key]
            db.execute('INSERT INTO remote_packages VALUES(?,?,?,?)',(snapshot_id,p.name,sid,json.dumps(remote)))
            maintainers=remote.get('maintainers')
            if not isinstance(maintainers,list) or not all(isinstance(m,str) and m for m in maintainers):
                continue
            for username in set(maintainers):
                pid=person(db,'arch_username',username,username,None,sid)
                evidence=dict(**source_info(db,sid),confidence='high',scope='current_remote_metadata',
                              installed_version=p.version,remote_version=remote_version(remote),
                              role='current Arch package maintainer; not local packager')
                db.execute('INSERT INTO person_packages VALUES(?,?,?,?,?,?)',
                           (snapshot_id,p.name,pid,'arch_maintainer',sid,json.dumps(evidence)))
    return dict(matched=len(matches),included=len(wanted),network_requests=client.requests,
                maintainers=db.execute("SELECT COUNT(DISTINCT person_id) FROM person_packages WHERE snapshot_id=? AND role='arch_maintainer'",(snapshot_id,)).fetchone()[0],
                errors=[])


def remote_version(remote):
    epoch=int(remote.get('epoch') or 0)
    return (f'{epoch}:' if epoch else '')+str(remote.get('pkgver','?'))+'-'+str(remote.get('pkgrel','?'))


def collect_packaging(db, packages, snapshot_id, client, limit, progress=lambda message:None):
    """Bounded pkgbase-deduplicated text/history + complete contributor statistics."""
    from .upstream import GitLabCollector
    seen=set();errors=[];collected=0
    for p in packages:
        base=p.base or p.name
        if p.origin!='official_match' or base in seen:continue
        seen.add(base)
        if collected>=limit:break
        try:
            project_path=quote('archlinux/packaging/packages/'+base,safe='')
            root='https://gitlab.archlinux.org/api/v4/projects/'+project_path
            project,_,project_source=client.json(root)
            branch=quote(project.get('default_branch') or 'main',safe='')
            body,_,build_source=client.get(root+'/repository/files/PKGBUILD/raw?ref='+branch)
            commits,headers,history_source=client.json(root+'/repository/commits?per_page=20')
            stats=GitLabCollector().collect(project['web_url'],client,3)
            text=body.decode()
            repository_candidates=[];source_urls=[]
            for block in re.finditer(r'^source(?:_[A-Za-z0-9_]+)?=\((.*?)\)',text,re.M|re.S):
                for match in re.finditer(r'(git\+)?(https?://[^\s\'"<>\)]+)',block.group(1)):
                    source=match.group(2).rstrip(';');source_urls.append(source)
                    repository=source.split('#',1)[0]
                    if '$' not in repository and (match.group(1) or repository.endswith('.git') or '/archive/' in repository):
                        from .upstream import identify
                        found=identify(repository)
                        repository_candidates.append(found[1] if found else repository)
            metadata=dict(kind='arch_packaging',project=project,pkgbase=base,pkgbuild_source_id=build_source,
                source_urls=sorted(set(source_urls)),repository_candidates=sorted(set(repository_candidates)),
                history=commits,history_partial=bool(headers.get('x-next-page')),history_source_id=history_source,
                contributors_complete=stats.complete,scope='current remote packaging history; not installed-version history')
            with db:
                source=db.execute('INSERT INTO data_sources(kind,location,collected_at,metadata_json) VALUES(?,?,?,?)',
                    ('arch_packaging',project['web_url'],now(),json.dumps(metadata))).lastrowid
                db.execute('INSERT OR REPLACE INTO packaging_records VALUES(?,?,?,?)',(snapshot_id,base,source,json.dumps(metadata)))
                related=[q for q in packages if q.origin=='official_match' and (q.base or q.name)==base]
                for q in related:
                    db.execute("DELETE FROM person_packages WHERE snapshot_id=? AND package_name=? AND role='packaging_contributor'",(snapshot_id,q.name))
                merged={}
                unknown=any(c.namespace=='unknown' for c in stats.contributors)
                for contributor in stats.contributors:
                    if contributor.is_bot or contributor.namespace=='unknown':continue
                    pid=person(db,contributor.namespace,contributor.identity,contributor.name,contributor.homepage,contributor.source_id)
                    entry=merged.setdefault(pid,dict(commits=0,source=contributor.source_id))
                    entry['commits']+=contributor.commits or 0
                for pid,entry in merged.items():
                    evidence=dict(**source_info(db,entry['source']),commits=entry['commits'],pkgbase=base,
                        complete=stats.complete and not unknown,role='packaging contributor',scope=metadata['scope'])
                    for q in related:
                        db.execute('INSERT INTO person_packages VALUES(?,?,?,?,?,?)',(snapshot_id,q.name,pid,'packaging_contributor',entry['source'],json.dumps(evidence)))
                    db.execute('INSERT INTO contributions(person_id,package_snapshot_id,package_name,role,commit_count,source_id,collected_at,completeness,metadata_json) VALUES(?,?,?,?,?,?,?,?,?)',
                        (pid,snapshot_id,base,'packaging_contributor',entry['commits'],entry['source'],now(),'complete' if stats.complete else 'partial',json.dumps(evidence)))
            collected+=1
            progress(f'Packaging {collected}/{limit}: {base} · {len(merged)} contributors · static PKGBUILD only')
        except (RequestBudget,RateLimit) as exc:
            errors.append(str(exc));break
        except CollectionError as exc:
            errors.append(str(exc))
    return dict(packaging_collected=collected,errors=errors)
