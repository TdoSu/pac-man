"""Extensible public-API collectors. No clones or remote code execution."""
from dataclasses import dataclass, field
import json
import re
import subprocess
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit, quote
from .db import now
from .network import CollectionError, RateLimit, RequestBudget
from .people_store import person, source_info

GITLAB_HOSTS={'gitlab.com','gitlab.gnome.org','gitlab.freedesktop.org','gitlab.archlinux.org'}


@dataclass
class Contributor:
    namespace: str
    identity: str
    name: str
    homepage: str | None
    commits: int | None
    source_id: int
    is_bot: bool = False
    last_contribution: str | None = None
    role: str = "upstream_contributor"
    first_contribution: str | None = None
    recent_commits: int | None = None


@dataclass
class UpstreamResult:
    canonical_url: str
    contributors: list[Contributor]
    complete: bool
    source_id: int
    metadata: dict = field(default_factory=dict)


class UpstreamCollector(Protocol):
    def collect(self, url: str, client, max_pages: int) -> UpstreamResult: ...


def identify(url):
    parsed=urlsplit(url)
    host=(parsed.hostname or '').lower()
    parts=[p for p in parsed.path.split('/') if p]
    if parsed.username or parsed.password or parsed.scheme not in ('http','https'):
        return None
    if host in ('github.com','www.github.com') and len(parts)>=2:
        owner,repo=parts[:2]
        repo=repo.removesuffix('.git')
        if not all(re.fullmatch(r'[A-Za-z0-9_.-]+',p) for p in (owner,repo)):
            return None
        return 'github','https://github.com/'+owner.lower()+'/'+repo.lower()
    if host in GITLAB_HOSTS and len(parts)>=2:
        if '-' in parts:
            parts=parts[:parts.index('-')]
        parts[-1]=parts[-1].removesuffix('.git')
        if not all(re.fullmatch(r'[A-Za-z0-9_.-]+',p) for p in parts):
            return None
        return 'gitlab','https://'+host+'/'+'/'.join(parts)
    return None


class GitHubCollector:
    def collect(self,url,client,max_pages=3):
        path=urlsplit(url).path
        repo,_,sid=client.json('https://api.github.com/repos'+path)
        if not isinstance(repo,dict) or not isinstance(repo.get('id'),int) or not repo.get('full_name'):
            raise CollectionError('invalid GitHub repository metadata')
        root='https://api.github.com/repos/'+repo['full_name']
        contributors=[];complete=False;pages=0
        for page in range(1,max_pages+1):
            data,headers,page_source=client.json(f'{root}/contributors?anon=1&per_page=100&page={page}')
            if not isinstance(data,list):
                raise CollectionError('invalid GitHub contributors response')
            pages=page
            for item in data:
                count=item.get('contributions',0)
                if not isinstance(count,int) or count<0:
                    raise CollectionError('invalid GitHub contribution count')
                is_bot=item.get('type')=='Bot' or str(item.get('login','')).endswith('[bot]')
                if isinstance(item.get('id'),int) and item.get('login'):
                    contributors.append(Contributor('github_id',str(item['id']),item['login'],
                        item.get('html_url'),count,page_source,is_bot))
                elif item.get('email'):
                    contributors.append(Contributor('git_email',item['email'].casefold(),item.get('name') or item['email'],
                        None,count,page_source,is_bot))
                else:
                    # Keep unidentified commit authors as unknown mass in allocation.
                    contributors.append(Contributor('unknown','unknown',item.get('name') or 'unknown',None,count,page_source,is_bot))
            has_next=bool(re.search(r'rel="next"',headers.get('link','')))
            if not has_next:
                complete=True
                break
        return UpstreamResult(repo['html_url'].removesuffix('/'),contributors,complete,sid,
            dict(platform='github',repository_id=repo['id'],default_branch=repo.get('default_branch'),
                 fork=repo.get('fork',False),mirror_url=repo.get('mirror_url'),pages=pages,period_start=None,period_end=None,
                 scope='GitHub default-branch contributor aggregate; API-cached; not installed-version attribution',
                 last_contribution=None,confidence='high for API identity/counts; allocation is a model'))


class GitLabCollector:
    def collect(self,url,client,max_pages=3):
        parsed=urlsplit(url)
        root='https://'+parsed.hostname+'/api/v4/projects/'+quote(parsed.path.strip('/'),safe='')
        repo,_,sid=client.json(root)
        if not isinstance(repo,dict) or not repo.get('id'):
            raise CollectionError('invalid GitLab repository response')
        contributors=[];complete=False
        for page in range(1,max_pages+1):
            data,headers,page_source=client.json(f'{root}/repository/contributors?per_page=100&page={page}')
            if not isinstance(data,list):
                raise CollectionError('invalid GitLab contributors response')
            for item in data:
                email=item.get('email')
                count=item.get('commits',0)
                if not isinstance(count,int) or count<0:
                    raise CollectionError('invalid GitLab commit count')
                contributors.append(Contributor('git_email' if email else 'unknown',email.casefold() if email else 'unknown',
                    item.get('name') or email or 'unknown',None,count,page_source,bool(item.get('bot',False))))
            if not headers.get('x-next-page') and 'rel="next"' not in headers.get('link',''):
                complete=True
                break
        return UpstreamResult(repo['web_url'],contributors,complete,sid,
             dict(platform='gitlab',repository_id=repo['id'],period_start=None,period_end=None,
                  scope='GitLab repository contributor aggregate; author-email identity, not verified account identity',
                  last_contribution=None,confidence='medium; declared author email'))


def normalize_url(url):
    parsed=urlsplit(url)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:
        return None
    return urlunsplit(('https',parsed.netloc.lower(),parsed.path.rstrip('/'),parsed.query,''))


def discover_projects(db,packages,snapshot_id,config=None):
    """A homepage creates a Project, but is not silently promoted to a source repository."""
    config=config or {}
    mappings=config.get('projects',{})
    source_id=config.get('_source_id')
    packaging={r['pkgbase']:json.loads(r['metadata_json']) for r in db.execute('SELECT * FROM packaging_records WHERE snapshot_id=?',(snapshot_id,))}
    old_links=list(db.execute('SELECT pp.package_name,pp.source_id,p.metadata_json FROM package_projects pp JOIN projects p ON p.id=pp.project_id WHERE pp.snapshot_id=?',(snapshot_id,)))
    old_manual={r['package_name']:json.loads(r['metadata_json']).get('manual',{}) for r in old_links}
    old_sources={r['package_name']:r['source_id'] for r in old_links}
    pending_entities={}
    with db:
        db.execute('DELETE FROM package_projects WHERE snapshot_id=?',(snapshot_id,))
        db.execute('DELETE FROM project_discovery WHERE snapshot_id=?',(snapshot_id,))
        for p in packages:
            if p.origin!='official_match':
                continue
            remote=db.execute('SELECT * FROM remote_packages WHERE snapshot_id=? AND package_name=?',(snapshot_id,p.name)).fetchone()
            supplied=next((mappings[key] for key in (p.name,p.base,p.url) if key in mappings),None)
            if supplied is not None and not isinstance(supplied,dict):raise ValueError('project mapping must be an object')
            manual={**old_manual.get(p.name,{}),**(supplied or {})}
            manual_source=source_id if supplied is not None else old_sources.get(p.name)
            observed_url=p.url or (json.loads(remote['metadata_json']).get('url','') if remote else '')
            homepage=normalize_url(manual.get('homepage') or observed_url)
            repository=manual.get('repository')
            origin='manual_source_mapping' if repository else None
            if not repository:
                for candidate in packaging.get(p.base or p.name,{}).get('repository_candidates',[]):
                    if normalize_url(candidate):
                        repository=candidate;origin='PKGBUILD_literal_source';break
            if not repository and identify(observed_url):
                repository=observed_url;origin='repository_URL_in_Arch_metadata'
            found=identify(repository or '')
            repository=(found[1] if found else normalize_url(repository)) if repository else None
            platform=found[0] if found else 'git' if repository else None
            canonical=repository or manual.get('project_key') or ('urn:upstream-project:'+str(manual['project_identity'].get('key','')) if manual.get('project_identity') else 'urn:arch-pkgbase:'+(p.base or p.name))
            alias=db.execute('SELECT project_id FROM project_aliases WHERE alias_url=?',(canonical,)).fetchone()
            metadata=dict(platform=platform,repository_url=repository,homepage=homepage,discovery=origin,
                          display_name=manual.get('name') or (repository.rstrip('/').split('/')[-1] if repository else p.base or p.name),
                          repository_kind=manual.get('repository_kind','declared_repository' if repository else 'homepage_only'),manual_source_id=manual_source,
                          allow_fork=manual.get('allow_fork',False),manual=manual,
                          reason='' if repository else 'No verified source repository; homepage retained as project only')
            if alias:
                project_id=alias[0]
                # Preserve a resolved redirect URL and discovery evidence.
                old=json.loads(db.execute('SELECT metadata_json FROM projects WHERE id=?',(project_id,)).fetchone()[0])
                metadata.update({k:v for k,v in old.items() if k in ('repository_id','canonical_repository_url')})
                db.execute('UPDATE projects SET metadata_json=? WHERE id=?',(json.dumps(metadata),project_id))
            else:
                db.execute('INSERT OR IGNORE INTO projects(canonical_url,metadata_json) VALUES(?,?)',(canonical,json.dumps(metadata)))
                project_id=db.execute('SELECT id FROM projects WHERE canonical_url=?',(canonical,)).fetchone()[0]
                db.execute('UPDATE projects SET metadata_json=? WHERE id=?',(json.dumps(metadata),project_id))
            db.execute('INSERT OR IGNORE INTO package_projects VALUES(?,?,?,?)',(snapshot_id,p.name,project_id,manual_source if manual else remote['source_id'] if remote else None))
            db.execute('INSERT INTO project_discovery VALUES(?,?,?,?,?,?)',(snapshot_id,p.name,project_id,
                'repository_identified' if repository else 'homepage_only',metadata['reason'],json.dumps(metadata)))
            if source_id and supplied is not None and ('organizations' in supplied or 'project_identity' in supplied):
                prior=pending_entities.get(project_id)
                if prior is not None and prior!=manual:raise ValueError('conflicting entity mappings for the same project')
                pending_entities[project_id]=manual
        from .entities import apply_project_entities
        for project_id,manual in pending_entities.items():
            apply_project_entities(db,project_id,manual,source_id,validate_only=True)
        for project_id,manual in pending_entities.items():
            apply_project_entities(db,project_id,manual,source_id)
    return db.execute('SELECT DISTINCT p.* FROM projects p JOIN package_projects pp ON pp.project_id=p.id WHERE pp.snapshot_id=?',
                      (snapshot_id,)).fetchall()


def save_result(db,project_id,result):
    """Latest observation is atomic; frozen historical analyses retain earlier evidence."""
    with db:
        # A complete earlier roster must not be silently replaced with a truncated new one.
        previous=db.execute('SELECT * FROM upstream_collections WHERE project_id=?',(project_id,)).fetchone()
        overlay=result.metadata.get('overlay',False)
        if previous and previous['complete'] and not result.complete and not overlay:
            return False
        if overlay:
            for role in result.metadata.get('overlay_roles',[]):
                db.execute('DELETE FROM person_projects WHERE project_id=? AND role=?',(project_id,role))
        else:
            replacement_roles={item.role for item in result.contributors}|{'upstream_contributor'}
            for replacement_role in replacement_roles:
                db.execute('DELETE FROM person_projects WHERE project_id=? AND role=?',(project_id,replacement_role))
        unknown_commits=0;unknown_people=0;known=[];bots=0
        for item in result.contributors:
            if item.is_bot:
                db.execute('INSERT INTO excluded_accounts(project_id,identity,reason,source_id,collected_at) VALUES(?,?,?,?,?)',
                    (project_id,item.namespace+':'+item.identity,'API bot flag or platform [bot] identity',item.source_id,now()))
                bots+=1
                continue
            if item.namespace=='unknown':
                unknown_people+=1
                unknown_commits+=item.commits or 0
                continue
            pid=person(db,item.namespace,item.identity,item.name,item.homepage,item.source_id)
            known.append((pid,item))
            record_contribution(db,pid,project_id,item.role,item.commits,item.source_id,
                result.metadata,complete=result.complete,first=item.first_contribution or result.metadata.get('first_contributions',{}).get(item.identity),last=item.last_contribution)
        # Multiple API entries with the same stable identity combine, not double allocate.
        merged={}
        for pid,item in known:
            entry=merged.setdefault((pid,item.role),dict(commits=0,commits_known=True,recent_commits=0,recent_known=True,last_contribution=item.last_contribution,first_contribution=item.first_contribution,
                                            **source_info(db,item.source_id)))
            entry['commits']+=item.commits or 0
            entry['commits_known'] &= item.commits is not None
            entry['recent_commits']+=item.recent_commits or 0
            entry['recent_known'] &= item.recent_commits is not None
        for (pid,role),meta in merged.items():
            if not meta.pop('commits_known'):meta['commits']=None
            if not meta.pop('recent_known'):meta['recent_commits']=None
            meta.update(result.metadata)
            db.execute('INSERT INTO person_projects VALUES(?,?,?,?,?,?,?,?)',
                       (pid,project_id,role,meta['source_id'],result.metadata.get('period_start'),result.metadata.get('period_end'),now(),json.dumps(meta)))
        metadata=dict(result.metadata,unknown_commits=unknown_commits,unknown_people=unknown_people,excluded_bots=bots,
                      identities=len(merged),canonical_url=result.canonical_url,complete=result.complete)
        complete=result.complete
        if previous and not overlay and not any(item.role in ('upstream_maintainer','core_maintainer') for item in result.contributors):
            old=json.loads(previous['metadata_json'])
            for key in ('maintainers_complete','manual_role_evidence'):
                if key in old:metadata[key]=old[key]
        if overlay and previous:
            old=json.loads(previous['metadata_json'])
            old.update(maintainers_complete=result.metadata.get('maintainers_complete',old.get('maintainers_complete',False)),
                       manual_role_evidence=result.metadata.get('sources',[]))
            metadata=old;complete=bool(previous['complete'])
        db.execute('INSERT OR REPLACE INTO upstream_collections VALUES(?,?,?,?,?)',
                   (project_id,result.source_id,now(),int(complete),json.dumps(metadata)))
    return True


def collect_upstream(db,packages,snapshot_id,client,max_projects=10,max_pages=3,package_scores=None,progress=lambda m:None,config=None,priority="missing",project_url=None):
    projects=discover_projects(db,packages,snapshot_id,config)
    priorities={}
    for row in db.execute('SELECT project_id,package_name FROM package_projects WHERE snapshot_id=?',(snapshot_id,)):
        priorities[row['project_id']]=priorities.get(row['project_id'],0)+(package_scores or {}).get(row['package_name'],{}).get('score',1)
    def priority_key(p):
        prior=db.execute('SELECT complete,collected_at FROM upstream_collections WHERE project_id=?',(p['id'],)).fetchone()
        if priority=='importance':return (0,-priorities.get(p['id'],0))
        if priority=='partial':return (0 if prior and not prior['complete'] else 1,-priorities.get(p['id'],0))
        if priority=='stale':return (prior['collected_at'] if prior else '',-priorities.get(p['id'],0))
        return (0 if not prior else 1 if not prior['complete'] else 2,-priorities.get(p['id'],0))
    projects=sorted(projects,key=priority_key)
    if project_url:
        match=identify(project_url)
        canonical=match[1] if match else normalize_url(project_url)
        projects=[p for p in projects if p['canonical_url']==canonical or json.loads(p['metadata_json']).get('repository_url')==canonical]
        if not projects:raise ValueError('requested project is not linked to this snapshot; add a manual project mapping')
    projects=[p for p in projects if json.loads(p['metadata_json']).get('repository_url') or json.loads(p['metadata_json']).get('manual',{}).get('people') or json.loads(p['metadata_json']).get('manual',{}).get('files')]
    collected=0;complete=0;errors=[];stopped_hosts=set()
    for row in projects[:max_projects]:
        meta=json.loads(row['metadata_json'])
        url=meta.get('repository_url') or row['canonical_url']
        if not meta.get('repository_url') and not meta.get('manual',{}).get('people') and not meta.get('manual',{}).get('files'):
            continue
        if urlsplit(url).hostname in stopped_hosts:
            continue
        meta['manual_source_id']=meta.get('manual_source_id') or (config or {}).get('_source_id')
        meta['_window']=(config or {}).get('_window')
        meta['deep_git_enabled']=bool((config or {}).get('_deep_git')) and bool(project_url)
        platform=meta.get('platform')
        from .extra_sources import collector_for
        collector=collector_for(meta)
        try:
            if collector is None:
                errors.append('unsupported source repository: '+url)
                continue
            result=collector.collect(url,client,max_pages)
            if (result.metadata.get('fork') and not meta.get('allow_fork')) or (result.metadata.get('mirror_url') and not meta.get('manual',{}).get('allow_mirror')):
                result.complete=False
                result.metadata['warning']='fork/mirror requires explicit allow_fork/allow_mirror mapping before score allocation'
            row_id=canonical_project(db,row['id'],result)
            result.metadata['repository_kind']=meta.get('repository_kind')
            save_result(db,row_id,result)
            with db:
                db.execute('INSERT INTO project_attempts(project_id,attempted_at,status) VALUES(?,?,?)',(row_id,now(),'complete' if result.complete else 'roles_only' if result.metadata.get('overlay') else 'partial'))
            collected+=1;complete+=int(result.complete)
            state='role evidence; contributor statistics preserved' if result.metadata.get('overlay') else 'complete' if result.complete else 'PARTIAL / unknown score'
            progress(f'Upstream {collected}/{min(max_projects,len(projects))}: {url} · {len(result.contributors)} identity observations · '+state)
        except RequestBudget as exc:
            errors.append(str(exc))
            break
        except RateLimit as exc:
            with db:db.execute('INSERT INTO project_attempts(project_id,attempted_at,status,error) VALUES(?,?,?,?)',(row['id'],now(),'rate_limited',str(exc)))
            errors.append(str(exc))
            stopped_hosts.add(urlsplit(url).hostname)
        except (CollectionError,ValueError,OSError,subprocess.SubprocessError,KeyError,TypeError) as exc:
            with db:db.execute('INSERT INTO project_attempts(project_id,attempted_at,status,error) VALUES(?,?,?,?)',(row['id'],now(),'failed',str(exc)))
            errors.append(str(exc))
            progress('Unknown: '+str(exc))
    return dict(identified_projects=len(projects),collected_projects=collected,complete_projects=complete,
                network_requests=client.requests,errors=errors)


def record_contribution(db,pid,project_id,role,count,source_id,metadata,complete=False,first=None,last=None):
    existing=db.execute('SELECT id FROM contributions WHERE person_id=? AND project_id=? AND role=? AND source_id=?',
                        (pid,project_id,role,source_id)).fetchone()
    if not existing:
        db.execute('INSERT INTO contributions(person_id,project_id,role,commit_count,first_contribution,last_contribution,period_start,period_end,source_id,collected_at,completeness,metadata_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
            (pid,project_id,role,count,first,last,metadata.get('period_start'),metadata.get('period_end'),source_id,now(),
             'complete' if complete else 'partial',json.dumps(metadata)))


def canonical_project(db,project_id,result):
    found=identify(result.canonical_url)
    canonical=found[1] if found else normalize_url(result.canonical_url)
    if not canonical:
        return project_id
    old=db.execute('SELECT * FROM projects WHERE id=?',(project_id,)).fetchone()
    existing=db.execute('SELECT id FROM projects WHERE canonical_url=?',(canonical,)).fetchone()
    target=existing[0] if existing else project_id
    with db:
        db.execute('INSERT OR REPLACE INTO project_aliases VALUES(?,?,?)',(old['canonical_url'],target,result.source_id))
        db.execute('INSERT OR REPLACE INTO project_aliases VALUES(?,?,?)',(canonical,target,result.source_id))
        if target!=project_id:
            for row in db.execute('SELECT * FROM package_projects WHERE project_id=?',(project_id,)).fetchall():
                db.execute('INSERT OR IGNORE INTO package_projects VALUES(?,?,?,?)',(row['snapshot_id'],row['package_name'],target,row['source_id']))
            db.execute('DELETE FROM package_projects WHERE project_id=?',(project_id,))
            db.execute('UPDATE project_discovery SET project_id=? WHERE project_id=?',(target,project_id))
        meta=json.loads(old['metadata_json']);meta.update(repository_id=result.metadata.get('repository_id'),canonical_repository_url=canonical)
        db.execute('UPDATE projects SET canonical_url=?,metadata_json=? WHERE id=?',(canonical,json.dumps(meta),target))
    return target
