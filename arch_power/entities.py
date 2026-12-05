"""Evidence-backed actor identities/roles; repository ownership never implies contribution."""
import json
import math
from urllib.parse import urlsplit
from .db import now
from .identity import resolution

PERSON_ROLES = {
    'upstream_author':'author', 'upstream_maintainer':'maintainer',
    'upstream_contributor':'code_contributor', 'project_founder':'founder',
    'core_maintainer':'core_maintainer', 'repository_owner':'repository_owner',
}
LEADERSHIP_ROLES={'founder','maintainer','core_maintainer'}
ORGANIZATION_ROLES={'code_contributor','sponsor','employer','foundation','repository_owner'}


def ensure_entity(db,kind,key,name,homepage=None,person_id=None,metadata=None):
    row=db.execute('SELECT id,entity_type FROM contribution_entities WHERE stable_key=?',(key,)).fetchone()
    if row and row['entity_type']!=kind:raise ValueError('entity identity changes type: '+key)
    if row:
        db.execute('UPDATE contribution_entities SET display_name=?,homepage=?,person_id=?,metadata_json=? WHERE id=?',
                   (name,homepage,person_id,json.dumps(metadata or {}),row['id']))
        return row['id']
    return db.execute('INSERT INTO contribution_entities(entity_type,stable_key,display_name,homepage,person_id,metadata_json) VALUES(?,?,?,?,?,?)',
                      (kind,key,name,homepage,person_id,json.dumps(metadata or {}))).lastrowid


def role(db,entity_id,project_id,name,source_id,evidence,origin):
    db.execute('INSERT OR REPLACE INTO entity_projects(entity_id,project_id,role,source_id,collected_at,origin,active,metadata_json) VALUES(?,?,?,?,?,?,1,?)',
               (entity_id,project_id,name,source_id,now(),origin,json.dumps(evidence)))


def public_url(value):
    if not isinstance(value,str):return False
    p=urlsplit(value)
    return p.scheme=='https' and bool(p.hostname) and not p.username and not p.password


def apply_project_entities(db,project_id,manual,source_id,*,validate_only=False):
    """Import explicit organizational evidence; sponsorship/owner roles cannot claim code weight."""
    organizations=manual.get('organizations',[])
    if not isinstance(organizations,list):raise ValueError('organizations must be a list')
    identity=manual.get('project_identity')
    if identity and (not isinstance(identity,dict) or not all(isinstance(identity.get(k),str) and identity[k].strip() for k in ('name','key','basis'))
                     or not public_url(identity.get('evidence_url'))):
        raise ValueError('project_identity requires key, name, HTTPS evidence_url, and basis')
    keys=set()
    # Validate everything before changing active evidence.
    for item in organizations:
        if not isinstance(item,dict) or not all(isinstance(item.get(k),str) and item[k].strip() for k in ('id','name')):
            raise ValueError('organization requires an explicit stable id and name')
        roles=item.get('roles',[])
        if not isinstance(roles,list) or not roles or not all(isinstance(r,str) for r in roles) or set(roles)-ORGANIZATION_ROLES:raise ValueError('organization requires supported explicit roles')
        if not public_url(item.get('source')) or not isinstance(item.get('basis'),str) or not item['basis'].strip():
            raise ValueError('organization relationship requires HTTPS source and evidence basis')
        claim=item.get('allocation')
        if claim is None:continue
        if not isinstance(claim,dict):raise ValueError('organization allocation must be an object')
        if 'code_contributor' not in roles:
            raise ValueError('sponsorship/employment/ownership alone cannot allocate contribution weight')
        share=claim.get('project_share')
        if isinstance(share,bool) or not isinstance(share,(int,float)) or not math.isfinite(share) or not 0<=share<=1:
            raise ValueError('organization project_share must be finite and between 0 and 1')
        if not isinstance(claim.get('basis'),str) or not claim['basis'].strip() or not public_url(claim.get('evidence_url')) or claim.get('non_overlapping') is not True:
            raise ValueError('organization allocation requires evidence, basis, and explicit non_overlapping=true')
        key=claim.get('contribution_key')
        if not isinstance(key,str) or not key or key in keys:
            raise ValueError('organization contribution_key must be unique within a project')
        keys.add(key)
        strategies=claim.get('strategies',['equal','commits','maintainer'])
        if not isinstance(strategies,list) or not strategies or not all(isinstance(s,str) for s in strategies) or set(strategies)-{'equal','commits','recent','maintainer'}:
            raise ValueError('unsupported organization allocation strategy')
        start,end=claim.get('period_start'),claim.get('period_end')
        if bool(start)!=bool(end):raise ValueError('organization contribution period requires both dates')
        if start:
            from datetime import date
            if date.fromisoformat(start)>date.fromisoformat(end):raise ValueError('organization period is reversed')
    if not source_id:
        raise ValueError('entity evidence requires a recorded configuration source')
    if validate_only:return
    with db:
        db.execute("UPDATE entity_projects SET active=0 WHERE project_id=? AND origin='manual_organization'",(project_id,))
        db.execute('UPDATE organization_allocations SET active=0 WHERE project_id=?',(project_id,))
        for item in organizations:
            eid=ensure_entity(db,'Organization','organization:'+item['id'],item['name'],item.get('homepage'),metadata={'source':item['source']})
            for name in set(item['roles']):
                role(db,eid,project_id,name,source_id,dict(url=item['source'],basis=item['basis'],confidence='explicit manual evidence'), 'manual_organization')
            claim=item.get('allocation')
            if claim is None:continue
            db.execute('INSERT INTO organization_allocations(project_id,entity_id,contribution_key,project_share,basis,evidence_url,source_id,created_at,metadata_json) VALUES(?,?,?,?,?,?,?,?,?)',
                (project_id,eid,claim['contribution_key'],claim['project_share'],claim['basis'],claim['evidence_url'],source_id,now(),json.dumps(claim)))


def sync_person_entities(db,project_ids):
    canonical=resolution(db)
    result={}
    with db:
        for project_id in project_ids:
            db.execute("UPDATE entity_projects SET active=0 WHERE project_id=? AND origin='person_project'",(project_id,))
        for row in db.execute('SELECT * FROM person_projects').fetchall():
            if row['project_id'] not in project_ids or row['role'] not in PERSON_ROLES:continue
            pid=canonical.get(row['person_id'],row['person_id'])
            p=db.execute('SELECT * FROM people WHERE id=?',(pid,)).fetchone()
            eid=ensure_entity(db,'Person','person:'+str(pid),p['display_name'],p['homepage'],pid)
            result[pid]=eid
            evidence=json.loads(row['metadata_json'])
            role(db,eid,row['project_id'],PERSON_ROLES[row['role']],row['source_id'],evidence,'person_project')
        ensure_entity(db,'Unknown','unknown','Unknown')
    return result


def project_identity(project,collection=None):
    """A pkgbase placeholder or generic homepage alone is not an identified upstream project."""
    meta=project['metadata']
    explicit=meta.get('manual',{}).get('project_identity')
    if explicit:
        return True,dict(kind='explicit_project_identity',url=explicit['evidence_url'],basis=explicit['basis'],name=explicit['name'])
    repository=meta.get('canonical_repository_url') or meta.get('repository_url')
    if public_url(repository):
        return True,dict(kind='declared_upstream_repository',url=repository,
                         basis='Repository identity declared by package metadata or an explicit source mapping; not an owner attribution')
    # Successful project-scoped contribution evidence can establish identity without GitHub.
    if collection and collection.get('source_id') and collection.get('metadata',{}).get('identities',0)>0:
        return True,dict(kind='project_scoped_contribution_source',basis='Recorded public project contributor/role evidence')
    return False,dict(kind='unidentified_upstream',url=meta.get('homepage'),
                      basis='Only pkgbase/homepage is known; source/project identity remains unconfirmed')
