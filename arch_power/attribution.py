"""Disjoint layered ledger. Full-project/leadership views never feed the mixed ledger."""
from collections import defaultdict
from copy import deepcopy
import json
import math
from .db import now
from .entities import ensure_entity,role,sync_person_entities,project_identity,LEADERSHIP_ROLES
from .scoring import METRICS
from .people_store import source_info

CATEGORIES=('person','organization','project_residual','package_residual','unknown')
TOLERANCE=1e-9


def zero():return {key:0.0 for key in METRICS}


def scaled(vector,fraction):return {key:vector[key]*fraction for key in METRICS}


def add(target,vector):
    for key in METRICS:target[key]+=vector[key]


def assert_equal(left,right,label):
    for key in METRICS:
        if not math.isfinite(left[key]) or left[key]<-TOLERANCE or not math.isclose(left[key],right[key],rel_tol=TOLERANCE,abs_tol=TOLERANCE):
            raise RuntimeError(f'layered attribution conservation failed: {label}/{key}')


def percentages(categories,total,weights):
    denominator=sum(total[k]*weights[k] for k in METRICS)
    return {name:sum(vector[k]*weights[k] for k in METRICS)/denominator if denominator>0 else None
            for name,vector in categories.items()}


def organization_claims(rules,available,strategy,window):
    """Absolute project shares may consume unallocated mass only; never take it from a person."""
    applicable=[];diagnostics=[]
    for rule in rules:
        meta=rule['metadata']
        if strategy not in meta.get('strategies',['equal','commits','maintainer']):continue
        period=(meta.get('period_start'),meta.get('period_end'))
        if any(period) and tuple(window or ())!=period:
            diagnostics.append(dict(rule_id=rule['id'],reason='statistics period does not match organization evidence'))
            continue
        if strategy=='recent' and (not window or not all(period)):
            diagnostics.append(dict(rule_id=rule['id'],reason='recent allocation requires matching dated organization evidence'))
            continue
        applicable.append(rule)
    requested=math.fsum(r['project_share'] for r in applicable)
    if requested>available+TOLERANCE:
        diagnostics.append(dict(rule_ids=[r['id'] for r in applicable],requested=requested,available=available,
                                reason='organization claims exceed unallocated project mass; no claims applied, no person mass removed'))
        return [],diagnostics
    return applicable,diagnostics


def build_layered_analysis(db,snapshot,package_vectors,projects,linked,project_weights,collections,
                           legacy_boards,project_rows,config,make_person_row,impact_for,window=None):
    total=zero()
    for name,vector in package_vectors.items():
        if any(not math.isfinite(v) or v<0 for v in vector.values()):raise ValueError('invalid package metric mass: '+name)
        add(total,vector)
    person_entities=sync_person_entities(db,set(projects))
    project_row_by_id={row['projects'][0]['id']:row for row in project_rows}
    identified={};evidence={};collectives={};project_sources={}
    for row in db.execute('SELECT * FROM package_projects WHERE snapshot_id=?',(snapshot['id'],)):
        if row['project_id'] in projects and row['source_id']:
            project_sources.setdefault(row['project_id'],row['source_id'])
    with db:
        for pid,project in projects.items():
            identified[pid],evidence[pid]=project_identity(project,collections.get(pid))
            source=project_sources.get(pid) or collections.get(pid,{}).get('source_id') or snapshot['source_id']
            info=source_info(db,source)
            evidence[pid]={'source':info,**info,**evidence[pid]}
            if identified[pid]:
                base=project_row_by_id[pid]
                name=evidence[pid].get('name') or base['name']
                homepage=project['metadata'].get('homepage') or evidence[pid].get('url')
                eid=ensure_entity(db,'Collective','project:'+str(pid),name+' 开发集体',homepage,metadata=evidence[pid])
                collectives[pid]=eid
                role(db,eid,pid,'project_collective',source,evidence[pid],'project_identity')
    entities={r['id']:dict(r) for r in db.execute('SELECT * FROM contribution_entities')}
    rules=defaultdict(list)
    for row in db.execute('SELECT * FROM organization_allocations WHERE active=1'):
        if row['project_id'] in projects:
            rules[row['project_id']].append({**dict(row),'metadata':json.loads(row['metadata_json'])})
    org_roles=defaultdict(list);leadership=defaultdict(dict)
    for row in db.execute('SELECT * FROM entity_projects WHERE active=1'):
        if row['project_id'] not in projects:continue
        entity=entities[row['entity_id']]
        source={**source_info(db,row['source_id']),**json.loads(row['metadata_json'])}
        if entity['entity_type']=='Organization':
            org_roles[row['project_id']].append(dict(entity_id=row['entity_id'],name=entity['display_name'],
                                                  role=row['role'],source=source))
        elif entity['entity_type']=='Person' and row['role'] in LEADERSHIP_ROLES:
            leadership[row['project_id']].setdefault(entity['person_id'],[]).append(source|{'role':row['role']})
    per_package=defaultdict(list)
    for pid,names in linked.items():
        for name in names:per_package[name].append(pid)
    boards={name:{} for name in ('mixed','organizations','project_leadership','project_leaderboard')}
    strategies={};ledger=[]

    def boundary_row(identity,name,kind,vector,names,pids,basis,sources):
        return dict(id=identity,name=name,entity_type=kind,metric_mass=vector,related=len(names),packages=sorted(names),
                    project_count=len(pids),projects=[deepcopy(project_row_by_id[pid]['projects'][0]) for pid in sorted(pids)],
                    homepage=project_row_by_id[next(iter(pids))]['homepage'] if len(pids)==1 else None,
                    roles=[{'Collective':'project_collective','Organization':'organization_contributor','Package':'package_residual','Unknown':'unknown'}[kind]],
                    aliases=[],commits=None,contributions=[],attribution_basis=basis,sources=sources,
                    completeness='residual (not a person-collection success)' if kind in ('Collective','Package') else 'evidence-backed allocation',
                    impact=impact_for(names),affected_packages=[],paths=[])

    for strategy,legacy in legacy_boards['upstream_contributor'].items():
        categories={name:zero() for name in CATEGORIES};diagnostics=[]
        person_vectors=defaultdict(zero);person_details=defaultdict(list);person_projects=defaultdict(set)
        organization_vectors=defaultdict(zero);organization_details=defaultdict(list);organization_projects=defaultdict(set)
        collective_rows=[];package_vectors_unassigned=defaultdict(zero);package_evidence=defaultdict(list)
        full_project_rows=[];project_ledgers={}
        legacy_by_id={int(row['id']):row for row in legacy['rows']}
        assignments=defaultdict(list)
        for person_id,row in legacy_by_id.items():
            for item in row.get('contributions',[]):
                if item.get('project_id') in projects and item.get('share') is not None and item['share']>0:
                    assignments[item['project_id']].append((person_id,item))
        for pid,vector in project_weights.items():
            if not identified[pid]:
                for name in linked[pid]:
                    add(package_vectors_unassigned[name],scaled(package_vectors[name],1/len(per_package[name])))
                    package_evidence[name].append(evidence[pid])
                continue
            shares=math.fsum(item['share'] for _,item in assignments[pid])
            if shares>1+TOLERANCE:raise RuntimeError('personal allocation exceeds project pool')
            remaining=max(0.0,1-shares)
            person_mass=zero();organization_mass=zero()
            allocation_rows=[]
            for person_id,item in assignments[pid]:
                mass=scaled(vector,item['share']);add(person_mass,mass);add(person_vectors[person_id],mass)
                person_details[person_id].append(item);person_projects[person_id].add(pid)
                eid=person_entities[person_id]
                allocation_rows.append(dict(entity_id=eid,person_id=person_id,entity_type='Person',name=entities[eid]['display_name'],
                                            share=item['share'],metrics=mass,basis='Existing '+strategy+' personal allocation',
                                            sources=item.get('sources',[])))
                ledger.append(dict(strategy=strategy,category='person',entity_id=eid,project_id=pid,package_name=None,
                                   share=item['share'],metrics=mass,evidence=item.get('sources',[])))
            accepted,issues=organization_claims(rules[pid],remaining,strategy,window)
            diagnostics.extend(dict(project_id=pid,**issue) for issue in issues)
            for claim in accepted:
                fraction=claim['project_share'];mass=scaled(vector,fraction);eid=claim['entity_id']
                add(organization_mass,mass);add(organization_vectors[eid],mass);organization_projects[eid].add(pid)
                source=dict(**source_info(db,claim['source_id']),evidence_url=claim['evidence_url'],basis=claim['basis'],
                            confidence='explicit non-overlapping manual allocation evidence',contribution_key=claim['contribution_key'])
                detail=dict(project_id=pid,url=projects[pid]['canonical_url'],share=fraction,metrics=vector,
                            assigned_metrics=mass,source=source,basis=claim['basis'])
                organization_details[eid].append(detail)
                allocation_rows.append(dict(entity_id=eid,entity_type='Organization',name=entities[eid]['display_name'],
                                            share=fraction,metrics=mass,basis=claim['basis'],sources=[source]))
                ledger.append(dict(strategy=strategy,category='organization',entity_id=eid,project_id=pid,package_name=None,
                                   share=fraction,metrics=mass,evidence=[source]))
            remaining=max(0.0,remaining-math.fsum(claim['project_share'] for claim in accepted))
            residual=scaled(vector,remaining)
            combined=zero()
            for value in (person_mass,organization_mass,residual):add(combined,value)
            assert_equal(combined,vector,'project '+str(pid)+'/'+strategy)
            for name,value in (('person',person_mass),('organization',organization_mass),('project_residual',residual)):
                add(categories[name],value)
            ledger.append(dict(strategy=strategy,category='project_residual',entity_id=collectives[pid],project_id=pid,
                               package_name=None,share=remaining,metrics=residual,evidence=[evidence[pid]]))
            applied_ids={claim['id'] for claim in accepted}
            claims=[dict(rule_id=claim['id'],entity_id=claim['entity_id'],name=entities[claim['entity_id']]['display_name'],
                         share=claim['project_share'],applied=claim['id'] in applied_ids,basis=claim['basis'],
                         evidence_url=claim['evidence_url'],strategies=claim['metadata'].get('strategies',['equal','commits','maintainer'])) for claim in rules[pid]]
            project_ledger=dict(organization_claims=claims,project_id=pid,metrics=vector,person_metrics=person_mass,organization_metrics=organization_mass,
                                residual_metrics=residual,allocations=allocation_rows,organizations=org_roles[pid],
                                residual_share=remaining,identity_evidence=evidence[pid],conservation=True)
            project_ledgers[str(pid)]=project_ledger
            full=deepcopy(project_row_by_id[pid]);full.update(entity_type='Collective',entity_id=collectives[pid],name=evidence[pid].get('name') or full['name'],homepage=entities[collectives[pid]]['homepage'],
                attribution_basis='Independent full-project view; never added to mixed attribution',
                project_allocation=project_ledger,sources=[evidence[pid]])
            full_project_rows.append(full)
            if any(residual.values()):
                row=boundary_row('collective:'+str(pid),entities[collectives[pid]]['display_name'],'Collective',residual,
                    linked[pid],{pid},'Identified project; only the share not allocated to people/organizations is retained here',[evidence[pid]])
                row.update(entity_id=collectives[pid],homepage=entities[collectives[pid]]['homepage'],project_allocation=project_ledger,members=full.get('members',[]))
                collective_rows.append(row)
        for name,vector in package_vectors.items():
            if not per_package.get(name):
                add(package_vectors_unassigned[name],vector)
                package_evidence[name].append(dict(**source_info(db,snapshot['source_id']),basis='No upstream project association'))
        package_rows=[]
        for name,vector in package_vectors_unassigned.items():
            add(categories['package_residual'],vector)
            package_rows.append(boundary_row('package-residual:'+name,name,'Package',vector,{name},set(),
                'Upstream identity is unconfirmed; retain package-level weight, not a fictitious project or person',package_evidence[name]))
            ledger.append(dict(strategy=strategy,category='package_residual',entity_id=None,project_id=None,package_name=name,
                               share=next((vector[k]/package_vectors[name][k] for k in METRICS if package_vectors[name][k]>0),0),
                               metrics=vector,evidence=package_evidence[name]))
        person_rows=[]
        for pid,vector in person_vectors.items():
            names=set().union(*(linked[project] for project in person_projects[pid]))
            row=make_person_row(pid,vector,names,person_projects[pid],'upstream_contributor',person_details[pid],legacy_by_id[pid].get('commits'))
            row.update(entity_type='Person',entity_id=person_entities[pid],
                       attribution_basis='Unchanged personal shares, counted once in identified projects')
            person_rows.append(row)
        organization_rows=[]
        for eid,vector in organization_vectors.items():
            names=set().union(*(linked[pid] for pid in organization_projects[eid]))
            row=boundary_row('organization:'+str(eid),entities[eid]['display_name'],'Organization',vector,names,
                            organization_projects[eid],'Explicit non-overlapping shares from remaining project mass',[])
            row.update(entity_id=eid,homepage=entities[eid]['homepage'],contributions=organization_details[eid])
            organization_rows.append(row)
        mixed=person_rows+organization_rows+collective_rows+package_rows
        organization_view=list(organization_rows)
        assigned_orgs=set(organization_vectors)
        observed_orgs=defaultdict(set);observed_sources=defaultdict(list);observed_roles=defaultdict(set)
        for project_id,relations in org_roles.items():
            for relation in relations:
                eid=relation['entity_id'];observed_orgs[eid].add(project_id)
                observed_sources[eid].append(relation['source']);observed_roles[eid].add(relation['role'])
        for eid,pids in observed_orgs.items():
            if eid in assigned_orgs:continue
            names=set().union(*(linked[project] for project in pids))
            row=boundary_row('organization:'+str(eid),entities[eid]['display_name'],'Organization',zero(),names,pids,
                'Organization relationship is recorded, but no reliable contribution share has been assigned',observed_sources[eid])
            row.update(entity_id=eid,homepage=entities[eid]['homepage'],roles=sorted(observed_roles[eid]),
                       completeness='observed relationship; contribution allocation unknown')
            organization_view.append(row)
        # All weighted inputs are anchored to known package records. Missing project/person
        # evidence is a residual at that known level; it does not create true Unknown mass.
        classified=zero()
        for vector in categories.values():add(classified,vector)
        assert_equal(classified,total,'global/'+strategy)
        mixed_total=zero()
        for row in mixed:add(mixed_total,row['metric_mass'])
        assert_equal(mixed_total,total,'mixed/'+strategy)
        personal_before=zero()
        for row in legacy['rows']:add(personal_before,row['metric_mass'])
        leadership_vectors=defaultdict(zero);leadership_projects=defaultdict(set);leadership_details=defaultdict(list)
        for pid,leaders in leadership.items():
            if not identified.get(pid) or not leaders:continue
            fraction=1/len(leaders)
            for person_id,sources in leaders.items():
                add(leadership_vectors[person_id],scaled(project_weights[pid],fraction));leadership_projects[person_id].add(pid)
                leadership_details[person_id].append(dict(project_id=pid,url=projects[pid]['canonical_url'],share=fraction,
                    metrics=project_weights[pid],assigned_metrics=scaled(project_weights[pid],fraction),sources=sources))
        leadership_rows=[]
        for pid,vector in leadership_vectors.items():
            names=set().union(*(linked[project] for project in leadership_projects[pid]))
            row=make_person_row(pid,vector,names,leadership_projects[pid],'project_leadership',leadership_details[pid])
            row.update(entity_type='Person',entity_id=person_entities[pid],attribution_basis='Independent leadership view: explicit founders/maintainers; excludes owners and sponsors')
            leadership_rows.append(row)
        for name,rows,scope in (
            ('mixed',mixed,'disjoint_layered_attribution'),('organizations',organization_view,'organization_slice_of_mixed'),
            ('project_leaderboard',full_project_rows,'independent_full_project_importance'),
            ('project_leadership',leadership_rows,'independent_explicit_leadership_view')):
            represented=zero()
            for row in rows:add(represented,row['metric_mass'])
            outside={key:max(0,total[key]-represented[key]) for key in METRICS}
            boards[name][strategy]=dict(rows=rows,total_metrics=total,unknown_metrics=categories['unknown'],
                                        outside_view_metrics=outside,scope=scope)
        fractions=percentages(categories,total,config['weights'])
        strategies[strategy]=dict(category_metrics=categories,fractions=fractions,project_ledgers=project_ledgers,
            diagnostics=diagnostics,conservation=True,
            comparison=dict(legacy_person_metrics=personal_before,legacy_unassigned_metrics=legacy['unknown_metrics'],
                            new_person_metrics=categories['person'],person_scores_preserved=all(math.isclose(row['metric_mass'][k],person_vectors.get(pid,zero())[k],abs_tol=TOLERANCE,rel_tol=TOLERANCE)
                                                        for pid,row in legacy_by_id.items() for k in METRICS)))
    identified_packages=set().union(*(linked[pid] for pid in projects if identified[pid])) if any(identified.values()) else set()
    return dict(boards=boards,strategies=strategies,ledger=ledger,total_metrics=total,
                identified_projects=sum(identified.values()),candidate_projects=len(projects),
                identified_project_packages=len(identified_packages),
                project_identity_policy='Declared source repository, explicit sourced project identity, or project-scoped public contribution evidence; pkgbase/homepage alone is insufficient',
                unknown_policy='All scored mass has a known package anchor. Project/person gaps remain at the highest confirmed layer, never relabeled as personal collection success.')
