"""Conservative, mass-conserving attribution of Phase 1 package metrics to people."""
from collections import defaultdict
from email.utils import parseaddr
import json
import math
from .db import now
from .dependencies import adjacency
from .graph import reverse_graph,distances,representative_path
from .identity import resolution
from .people_store import person,source_info
from .scoring import METRICS

STRATEGIES=('equal','commits','recent','maintainer')
ROLE_LABELS={'packager':'Arch Packager','arch_maintainer':'Arch Package Maintainer',
             'packaging_contributor':'Arch Packaging Contributor','upstream_author':'Upstream Author',
             'upstream_maintainer':'Upstream Maintainer','upstream_contributor':'Upstream Contributor',
             'project_founder':'Project Founder','core_maintainer':'Core Maintainer','repository_owner':'Repository Owner',
             'project_leadership':'Project Leadership','project_collective':'Project Collective',
             'organization_contributor':'Organization Contributor','package_residual':'Package Residual','unknown':'Unknown'}


def zero():return dict.fromkeys(METRICS,0.0)


def add(target,source,share=1):
    for key in METRICS:target[key]+=source[key]*share


def distribution(roster,complete,strategy='commits',unknown_commits=0,unknown_people=0,period=None,window=None,maintainers_complete=False):
    """Missing/truncated statistics never give a few known people the entire pool."""
    if strategy=='maintainer':
        eligible={p:r for p,r in roster.items() if {'upstream_maintainer','core_maintainer'} & set(r.get('roles',[]))}
        if not maintainers_complete or not eligible:return {},1.0
        return {p:1/len(eligible) for p in eligible},0.0
    if not complete or not roster:return {},1.0
    if strategy=='equal':
        total=len(roster)+unknown_people
        return {p:1/total for p in roster},unknown_people/total
    key='commits'
    if strategy=='recent':
        if not window or tuple(period or ())!=tuple(window):return {},1.0
        key='recent_commits'
    elif strategy!='commits':raise ValueError('unknown contribution allocation strategy')
    if any(r.get(key) is None for r in roster.values()):return {},1.0
    values={p:float(r[key]) for p,r in roster.items()}
    if any(not math.isfinite(v) or v<0 for v in values.values()) or unknown_commits<0:
        raise ValueError('contribution counts must be nonnegative and finite')
    total=sum(values.values())+unknown_commits
    if not total:return {},1.0
    return {p:v/total for p,v in values.items() if v},unknown_commits/total


def import_packagers(db,snapshot,packages):
    with db:
        db.execute("DELETE FROM person_packages WHERE snapshot_id=? AND role='packager'",(snapshot['id'],))
        for p in packages:
            if p.origin!='official_match':continue
            name,email=parseaddr(p.packager)
            if not email or '@' not in email:continue
            pid=person(db,'git_email',email.casefold(),name or email,None,snapshot['source_id'])
            meta=dict(**source_info(db,snapshot['source_id']),confidence='observed local packager string; not a verified platform account',
                      scope='local installed version '+p.version,commits=None)
            db.execute('INSERT INTO person_packages VALUES(?,?,?,?,?,?)',
                       (snapshot['id'],p.name,pid,'packager',snapshot['source_id'],json.dumps(meta)))


def build_people_analysis(db,snapshot,packages,deps,scores,config,allocation='commits',window=None):
    import_packagers(db,snapshot,packages)
    canonical=resolution(db)
    people={r['id']:dict(r) for r in db.execute('SELECT * FROM people')}
    aliases=defaultdict(list)
    for row in db.execute('SELECT * FROM person_aliases'):
        aliases[canonical.get(row['person_id'],row['person_id'])].append(row['namespace']+':'+row['value'])
    graph=adjacency(packages,deps,config['include_optional']);reverse=reverse_graph(graph)
    reach={p:set(distances(reverse,p)) for p in graph}
    package_vectors={n:s['normalized'] for n,s in scores.items()}
    total=zero()
    for vector in package_vectors.values():add(total,vector)
    person_roles=defaultdict(set)
    package_rosters=defaultdict(lambda:defaultdict(dict))
    for row in db.execute('SELECT * FROM person_packages WHERE snapshot_id=?',(snapshot['id'],)):
        pid=canonical.get(row['person_id'],row['person_id'])
        package_rosters[row['role']][row['package_name']][pid]=json.loads(row['metadata_json'])
        person_roles[pid].add(row['role'])
    linked=defaultdict(set)
    for row in db.execute('SELECT * FROM package_projects WHERE snapshot_id=?',(snapshot['id'],)):
        if row['package_name'] in scores:linked[row['project_id']].add(row['package_name'])
    projects={r['id']:{**dict(r),'metadata':json.loads(r['metadata_json'])} for r in db.execute('SELECT * FROM projects') if r['id'] in linked}
    project_weights={pid:zero() for pid in linked}
    per_package=defaultdict(list)
    for pid,names in linked.items():
        for name in names:per_package[name].append(pid)
    for name,pids in per_package.items():
        for pid in pids:add(project_weights[pid],package_vectors[name],1/len(pids))
    collections={r['project_id']:{**dict(r),'metadata':json.loads(r['metadata_json'])} for r in db.execute('SELECT * FROM upstream_collections')}
    project_rosters=defaultdict(dict)
    records=list(db.execute('SELECT * FROM person_projects'))
    from .upstream import record_contribution
    with db:
        for row in records:
            if row['project_id'] not in linked:continue
            meta=json.loads(row['metadata_json'])
            record_contribution(db,row['person_id'],row['project_id'],row['role'],meta.get('commits'),row['source_id'],meta,
                complete=bool(collections.get(row['project_id'],{}).get('complete')),first=meta.get('first_contribution'),last=meta.get('last_contribution'))
    for row in records:
        if row['project_id'] not in linked:continue
        pid=canonical.get(row['person_id'],row['person_id']);meta=json.loads(row['metadata_json'])
        entry=project_rosters[row['project_id']].setdefault(pid,dict(commits=0,recent_commits=0,roles=[],sources=[]))
        entry['roles'].append(row['role']);entry['sources'].append(meta);person_roles[pid].add(row['role'])
        # Counts belong to contributor observations, not author/maintainer labels.
        if row['role']=='upstream_contributor':
            for key in ('commits','recent_commits'):
                value=meta.get(key)
                entry[key]=(entry[key]+value) if entry[key] is not None and value is not None else None
    for roster in project_rosters.values():
        for entry in roster.values():
            if 'upstream_contributor' not in entry['roles']:
                entry['commits']=None;entry['recent_commits']=None
    collections={r['project_id']:{**dict(r),'metadata':json.loads(r['metadata_json'])} for r in db.execute('SELECT * FROM upstream_collections')}

    def make_row(pid,vector,names,project_ids,role,details,commits=None):
        p=people[pid];affected=set()
        for name in names:affected.update(reach.get(name,set()))
        affected-=names
        paths=[]
        for name in sorted(names,key=lambda n:-len(reach.get(n,set())))[:2]:
            roots=distances(reverse,name)
            if roots:
                root=max(roots,key=roots.get)
                paths.append(representative_path(graph,root,name))
        return dict(id=str(pid),name=p['display_name'],homepage=p['homepage'],roles=sorted(person_roles[pid]|{role}),aliases=sorted(set(aliases[pid])),
                    metric_mass=vector,related=len(names),packages=sorted(names),project_count=len(project_ids),commits=commits,
                    projects=[dict(id=project_id,url=projects[project_id]['canonical_url'],
                                   kind=projects[project_id]['metadata'].get('repository_kind')) for project_id in sorted(project_ids) if project_id in projects],
                    contributions=details,completeness='attributed' if any(vector.values()) else 'observed only / allocation unknown',
                    impact=dict(direct=len(names),indirect=len(affected),coverage=len(names|affected)/len(graph) if graph else 0,
                                explanation='范围取关联包及其反向可达包的并集；重复路径和 split packages 去重。候选 provider 使范围可能高估。'),
                    affected_packages=sorted(affected)[:50],paths=paths)

    boards={}
    for role in ('packager','arch_maintainer','packaging_contributor'):
        variants={}
        for strategy in STRATEGIES:
            vectors=defaultdict(zero);names=defaultdict(set);details=defaultdict(list);unknown=zero()
            for name,vector in package_vectors.items():
                roster=package_rosters[role].get(name,{})
                if role=='packaging_contributor':
                    clean={pid:dict(commits=meta.get('commits'),recent_commits=meta.get('recent_commits')) for pid,meta in roster.items()}
                    complete=bool(roster) and all(m.get('complete') for m in roster.values())
                    shares,unused=distribution(clean,complete,'commits' if strategy=='maintainer' else strategy,
                                               period=next(iter(roster.values()),{}).get('period'),window=window)
                else:
                    shares={pid:1/len(roster) for pid in roster} if roster else {};unused=0 if roster else 1
                add(unknown,vector,unused)
                for pid,share in shares.items():
                    add(vectors[pid],vector,share);names[pid].add(name)
                    details[pid].append(dict(package=name,share=share,metrics=vector,assigned_metrics={k:vector[k]*share for k in METRICS},source=roster[pid]))
            rows=[make_row(pid,v,names[pid],{project for name in names[pid] for project in per_package[name]},role,details[pid]) for pid,v in vectors.items()]
            variants[strategy]=dict(rows=rows,total_metrics=total,unknown_metrics=unknown)
        boards[role]=variants
    for board_role in ('upstream_contributor','upstream_maintainer'):
        variants={}
        for strategy in STRATEGIES:
            vectors=defaultdict(zero);names=defaultdict(set);pids=defaultdict(set);details=defaultdict(list);counts=defaultdict(int);unknown=zero()
            mapped=zero()
            for project_id,vector in project_weights.items():
                add(mapped,vector)
                collection=collections.get(project_id,{})
                meta=collection.get('metadata',{})
                roster=project_rosters.get(project_id,{})
                scheme='maintainer' if board_role=='upstream_maintainer' else strategy
                eligible=roster if scheme=='maintainer' else {pid:r for pid,r in roster.items() if 'upstream_contributor' in r['roles']}
                shares,unused=distribution(eligible,bool(collection.get('complete')),scheme,
                    meta.get('unknown_commits',0),meta.get('unknown_people',0),
                    period=(meta.get('period_start'),meta.get('period_end')),window=window,
                    maintainers_complete=bool(meta.get('maintainers_complete')))
                add(unknown,vector,unused)
                for pid,share in shares.items():
                    add(vectors[pid],vector,share);names[pid].update(linked[project_id]);pids[pid].add(project_id)
                    if roster[pid]['commits'] is not None:counts[pid]+=roster[pid]['commits']
                    details[pid].append(dict(project_id=project_id,url=projects[project_id]['canonical_url'],share=share,
                        commits=roster[pid]['commits'],recent_commits=roster[pid].get('recent_commits'),
                        metrics=vector,assigned_metrics={k:vector[k]*share for k in METRICS},sources=roster[pid]['sources'],
                        complete=bool(collection.get('complete')),scope=meta.get('scope'),period_start=meta.get('period_start'),period_end=meta.get('period_end')))
            for key in METRICS:unknown[key]+=total[key]-mapped[key]
            # Observed people from partial rosters remain inspectable with zero ALLOCATED mass.
            for project_id,roster in project_rosters.items():
                for pid,record in roster.items():
                    if board_role not in record['roles']:continue
                    vectors.setdefault(pid,zero())
                    if project_id not in pids[pid]:
                        names[pid].update(linked[project_id]);pids[pid].add(project_id)
                        if record['commits'] is not None:counts[pid]+=record['commits']
                        details[pid].append(dict(project_id=project_id,url=projects[project_id]['canonical_url'],share=None,
                            commits=record['commits'],recent_commits=record.get('recent_commits'),metrics=project_weights[project_id],
                            assigned_metrics=zero(),sources=record['sources'],complete=bool(collections.get(project_id,{}).get('complete')),
                            scope=collections.get(project_id,{}).get('metadata',{}).get('scope')))
            rows=[make_row(pid,v,names[pid],pids[pid],board_role,details[pid],counts.get(pid)) for pid,v in vectors.items()]
            variants[strategy]=dict(rows=rows,total_metrics=total,unknown_metrics=unknown)
        boards[board_role]=variants
    project_rows=[]
    for pid,vector in project_weights.items():
        collection=collections.get(pid,{})
        meta=projects[pid]['metadata'];name=projects[pid]['metadata'].get('display_name') or projects[pid]['canonical_url'].rstrip('/').split('/')[-1]
        attempt=db.execute('SELECT status,error FROM project_attempts WHERE project_id=? ORDER BY id DESC LIMIT 1',(pid,)).fetchone()
        if collection:
            known_roles={role for r in project_rosters.get(pid,{}).values() for role in r['roles']}
            state='no_contributors' if not known_roles else 'complete' if collection.get('complete') else 'maintainers_only' if known_roles=={'upstream_maintainer'} else 'authors_only' if known_roles=={'upstream_author'} else 'roles_only' if 'upstream_contributor' not in known_roles else 'partial'
        else:
            state=attempt['status'] if attempt else 'unsupported' if meta.get('platform')=='git' else 'homepage_only' if not meta.get('repository_url') else 'not_collected'
        project_rows.append(dict(id='project:'+str(pid),name=name,homepage=projects[pid]['canonical_url'],roles=['upstream_project'],
            metric_mass=vector,related=len(linked[pid]),packages=sorted(linked[pid]),project_count=1,commits=None,aliases=[],
            projects=[dict(id=pid,url=projects[pid]['canonical_url'],kind=meta.get('repository_kind'))],contributions=[],completeness=state,
            members=[dict(id=str(person_id),name=people[person_id]['display_name'],homepage=people[person_id]['homepage'],roles=record['roles'],commits=record['commits'],sources=record['sources'],aliases=aliases[person_id]) for person_id,record in project_rosters.get(pid,{}).items()],
            impact=dict(direct=len(linked[pid]),indirect=len(set().union(*(reach[n] for n in linked[pid]))-linked[pid]),
                        coverage=len(linked[pid]|set().union(*(reach[n] for n in linked[pid])))/len(graph) if graph else 0,
                        explanation='项目多个二进制包的权重累加；依赖影响按集合去重。'),
            reason=meta.get('reason') or collection.get('metadata',{}).get('warning','') or (attempt['error'] if attempt else ''),paths=[],affected_packages=[]))
    project_unknown=zero()
    for name in scores:
        if not per_package.get(name):add(project_unknown,package_vectors[name])
    boards['projects']={s:dict(rows=project_rows,total_metrics=total,unknown_metrics=project_unknown) for s in STRATEGIES}
    # Every role/strategy has its own complete conservation identity; boards are never added together.
    for role,variants in boards.items():
        for strategy,board in variants.items():
            for key in METRICS:
                mass=sum(r['metric_mass'][key] for r in board['rows'])+board['unknown_metrics'][key]
                if not math.isclose(mass,total[key],rel_tol=1e-9,abs_tol=1e-9):
                    raise RuntimeError(f'attribution mass mismatch: {role}/{strategy}/{key}')
    source_stats=[]
    for row in db.execute("SELECT substr(url,9,instr(substr(url,9),'/')-1) AS host,COUNT(*) AS attempts,SUM(CASE WHEN error IS NULL THEN 1 ELSE 0 END) AS succeeded FROM network_requests GROUP BY host"):
        source_stats.append(dict(row))
    roster_people={canonical.get(r[0],r[0]) for r in db.execute('SELECT person_id FROM person_packages WHERE snapshot_id=? UNION SELECT pp.person_id FROM person_projects pp JOIN package_projects p ON p.project_id=pp.project_id WHERE p.snapshot_id=?',(snapshot['id'],snapshot['id']))}
    coverage=dict(installed=len(packages),included=len(scores),arch_maintainer_packages=len(package_rosters['arch_maintainer']),
        project_packages=len(per_package),projects=len(projects),repository_projects=sum(bool(p['metadata'].get('repository_url')) for p in projects.values()),
        complete_projects=sum(bool(collections.get(pid,{}).get('complete')) for pid in projects),
        partial_projects=sum(pid in collections and not collections[pid]['complete'] for pid in projects),
        uncollected_projects=sum(pid not in collections for pid in projects),recognized_people=len(roster_people),
        requests=source_stats,excluded_bots=db.execute('SELECT COUNT(*) FROM excluded_accounts').fetchone()[0],
        important_unknown=sorted([r for r in project_rows if r['completeness']!='complete'],key=lambda r:-sum(r['metric_mass'].values()))[:20])
    def impact_for(names):
        affected=set()
        for name in names:affected.update(reach.get(name,set()))
        affected-=set(names)
        return dict(direct=len(names),indirect=len(affected),coverage=len(set(names)|affected)/len(graph) if graph else 0,
                    explanation='关联包与反向可达包按集合去重；影响估算不代表移除个人、组织或软件包的实际结果。')
    from .attribution import build_layered_analysis
    layered=build_layered_analysis(db,snapshot,package_vectors,projects,linked,project_weights,collections,
                                   boards,project_rows,config,make_row,impact_for,window)
    boards.update(layered.pop('boards'))
    coverage.update(package_data_coverage=len(scores)/len(packages) if packages else None,
                    identified_projects=layered['identified_projects'],
                    identified_project_packages=layered['identified_project_packages'],
                    upstream_project_identification_coverage=layered['identified_project_packages']/len(scores) if scores else None)
    from .avatars import avatar_payload
    return dict(layered=layered,avatars=avatar_payload(db),boards=boards,coverage=coverage,default_allocation=allocation,window=window,role_labels=ROLE_LABELS,
                analyzed_at=now(),identity_policy='stable IDs / explicit mailmap/manual maps only; original aliases retained')
