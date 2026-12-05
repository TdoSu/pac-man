"""Manual rosters, public identity files, and explicitly enabled local/deep Git history."""
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit,quote,urlencode
from .db import now
from .network import CollectionError
from .upstream import Contributor,UpstreamResult

ROLES={'upstream_author','upstream_maintainer','upstream_contributor','project_founder','core_maintainer','repository_owner'}


class ManualCollector:
    def __init__(self,metadata):self.metadata=metadata
    def collect(self,url,client,max_pages=3):
        config=self.metadata.get('manual',{})
        people=[];sid=self.metadata.get('manual_source_id')
        if not sid:
            with client.db:
                sid=client.db.execute('INSERT INTO data_sources(kind,location,collected_at,metadata_json) VALUES(?,?,?,?)',
                    ('manual_project',url,now(),json.dumps(config))).lastrowid
        if config.get('roster_source'):
            body,_,sid=client.get(config['roster_source'])
            if config.get('evidence_text') and config['evidence_text'] not in body.decode(errors='replace'):
                raise CollectionError('manual roster evidence text no longer matches public source')
        for index,item in enumerate(config.get('people',[])):
            identity=item.get('identity') or ('git_email:'+item['email'].casefold() if item.get('email') else f'source_entry:{sid}:{index}')
            namespace,sep,value=identity.partition(':')
            if not sep or not value:
                raise ValueError('manual identity must be namespace:value')
            count=item.get('commits')
            if count is not None and (not isinstance(count,int) or count<0):
                raise ValueError('manual commit count must be nonnegative or null')
            roles=item.get('roles',['upstream_contributor'])
            for role in roles:
                if role not in ROLES:raise ValueError('unsupported upstream role '+role)
                people.append(Contributor(namespace,value,item.get('name') or value,item.get('homepage'),count,sid,
                    bool(item.get('bot',False)),item.get('last_contribution'),role,item.get('first_contribution'),item.get('recent_commits')))
        for spec in config.get('files',[]):
            body,_,file_source=client.get(spec['url'])
            role=spec.get('role','upstream_author')
            if role not in ROLES:raise ValueError('invalid identity-file role')
            for index,line in enumerate(body.decode(errors='replace').splitlines()):
                # Parse explicit name/email records, not headings or arbitrary free text.
                match=re.search(r'^\s*(?:M:\s*)?([^<>]+?)\s*<([^<>\s]+@[^<>\s]+)>',line)
                if not match:continue
                name,email=match.groups()
                people.append(Contributor('git_email',email.casefold(),name.strip(),None,None,file_source,False,None,role))
        complete=bool(config.get('contributors_complete',False))
        metadata=dict(platform='manual/files',period_start=config.get('period_start'),period_end=config.get('period_end'),
            maintainers_complete=bool(config.get('maintainers_complete',False)),
            scope='User-supplied project mapping / explicit identity-file records; roles not inferred from ownership',
            confidence='manual configuration; inspect linked source evidence',last_contribution=None,
            sources=[f['url'] for f in config.get('files',[])]+([config['roster_source']] if config.get('roster_source') else []),
            overlay=not any(p.role=='upstream_contributor' for p in people),
            overlay_roles=sorted({p.role for p in people}))
        return UpstreamResult(url,people,complete,sid,metadata)


class GitCollector:
    def __init__(self,metadata):self.metadata=metadata
    def collect(self,url,client,max_pages=3):
        config=self.metadata.get('manual',{})
        local=config.get('local_git')
        env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null')
        base=['git','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false','-c','credential.helper=']
        if not local:
            if not self.metadata.get('deep_git_enabled'):
                raise CollectionError('generic Git requires configured local_git or explicit --deep-git for this project')
            parsed=urlsplit(url)
            if parsed.scheme!='https' or parsed.username or parsed.password:
                raise CollectionError('deep Git only supports credential-free HTTPS URLs')
            root=Path(self.metadata.get('git_cache','data/git-cache'))
            root.mkdir(parents=True,exist_ok=True)
            local=str((root/hashlib.sha256(url.encode()).hexdigest()).resolve())
            if not Path(local).exists():
                subprocess.run(base+['clone','--bare','--filter=blob:none','--',url,local],env=env,check=True,
                               stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=300)
            elif client.refresh:
                subprocess.run(base+['-C',local,'fetch','--filter=blob:none','origin'],env=env,check=True,
                               stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=300)
        try:
            shallow=subprocess.run(base+['-C',str(local),'rev-parse','--is-shallow-repository'],env=env,check=True,capture_output=True,text=True,timeout=20).stdout.strip()=='true'
            # %aN/%aE apply Git's mailmap. No checkout, hooks, builds, or scripts are run.
            result=subprocess.run(base+['-C',str(local),'log','--no-show-signature','--use-mailmap','--format=%aN%x00%aE%x00%aI'],
                                  env=env,check=True,capture_output=True,text=True,timeout=120)
        except (subprocess.SubprocessError,OSError) as exc:
            raise CollectionError('Git history read failed: '+type(exc).__name__) from exc
        counts=defaultdict(lambda:dict(count=0,first=None,last=None,name=''))
        window=self.metadata.get('_window')
        for line in result.stdout.splitlines():
            parts=line.split('\0')
            if len(parts)!=3:continue
            name,email,date=parts
            if not email:continue
            if window and not window[0]<=date[:10]<=window[1]:continue
            item=counts[email.casefold()];item['count']+=1;item['name']=name
            item['first']=min(item['first'] or date,date);item['last']=max(item['last'] or date,date)
        with client.db:
            sid=client.db.execute('INSERT INTO data_sources(kind,location,collected_at,metadata_json) VALUES(?,?,?,?)',
                ('git_log',url,now(),json.dumps(dict(local_path=str(local),shallow=shallow,scope='default HEAD history',window=window)))).lastrowid
        contributors=[Contributor('git_email',email,item['name'],None,item['count'],sid,False,item['last'],
                                 'upstream_contributor',item['first'],item['count'] if window else None) for email,item in counts.items()]
        return UpstreamResult(url,contributors,not shallow,sid,
            dict(platform='git',scope='Git HEAD author history with mailmap',period_start=window[0] if window else None,
                 period_end=window[1] if window else None,confidence='declared Git author email; not verified account ownership',
                 first_contributions={email:item['first'] for email,item in counts.items()}))


class WindowAPICollector:
    def __init__(self,platform,window):self.platform,self.window=platform,window
    def collect(self,url,client,max_pages=3):
        parsed=urlsplit(url);since,until=self.window
        if self.platform=='github':
            root='https://api.github.com/repos'+parsed.path
            repo,_,sid=client.json(root);endpoint=root+'/commits'
        else:
            root='https://'+parsed.hostname+'/api/v4/projects/'+quote(parsed.path.strip('/'),safe='')
            repo,_,sid=client.json(root);endpoint=root+'/repository/commits'
        rows={};seen=set();complete=False
        for page in range(1,max_pages+1):
            query=urlencode(dict(since=since+'T00:00:00Z',until=until+'T23:59:59Z',page=page,per_page=100))
            data,headers,page_source=client.json(endpoint+'?'+query)
            if not isinstance(data,list):raise CollectionError('invalid commit-history response')
            for item in data:
                sha=item.get('sha') or item.get('id')
                if not sha or sha in seen:continue
                seen.add(sha)
                if self.platform=='github':
                    author=item.get('author') or {};commit_author=item.get('commit',{}).get('author',{})
                    ns='github_id' if author.get('id') else 'git_email'
                    identity=str(author['id']) if author.get('id') else commit_author.get('email')
                    name=author.get('login') or commit_author.get('name')
                    home=author.get('html_url');date=commit_author.get('date');bot=author.get('type')=='Bot'
                else:
                    ns='git_email';identity=item.get('author_email');name=item.get('author_name');home=None
                    date=item.get('authored_date');bot=False
                if not identity:ns,identity='unknown','unknown'
                key=(ns,identity)
                if key not in rows:rows[key]=Contributor(ns,identity,name or identity,home,0,page_source,bot,date,
                                                        'upstream_contributor',date,0)
                entry=rows[key];entry.commits+=1;entry.recent_commits+=1
                if date:
                    entry.first_contribution=min(entry.first_contribution or date,date)
                    entry.last_contribution=max(entry.last_contribution or date,date)
            if not headers.get('x-next-page') and 'rel="next"' not in headers.get('link',''):
                complete=True;break
        canonical=repo.get('html_url') or repo.get('web_url') or url
        return UpstreamResult(canonical,list(rows.values()),complete,sid,
            dict(platform=self.platform,repository_id=repo.get('id'),fork=repo.get('fork',False),
                 scope='Bounded default-branch API commit history; deduplicated by SHA; author dates may differ from commit dates',
                 period_start=since,period_end=until,confidence='public API observations'))


def collector_for(metadata):
    from .upstream import GitHubCollector,GitLabCollector
    manual=metadata.get('manual',{})
    if manual.get('local_git') or metadata.get('deep_git_enabled'):return GitCollector(metadata)
    if manual.get('people') or manual.get('files'):return ManualCollector(metadata)
    if metadata.get('_window') and metadata.get('platform') in ('github','gitlab'):
        return WindowAPICollector(metadata['platform'],metadata['_window'])
    if metadata.get('platform')=='github':return GitHubCollector()
    if metadata.get('platform')=='gitlab':return GitLabCollector()
    if metadata.get('platform')=='git':return GitCollector(metadata)
    return None
