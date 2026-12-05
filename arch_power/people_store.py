import json
from .db import now


def person(db, namespace, identity, display_name, homepage, source_id):
    """Only stable IDs or explicit email identity; NEVER merge by display name."""
    alias = db.execute('SELECT person_id FROM person_aliases WHERE namespace=? AND value=?',(namespace,str(identity))).fetchone()
    if alias:
        pid = alias[0]
        db.execute('UPDATE people SET display_name=?,homepage=? WHERE id=?',(display_name,homepage,pid))
    else:
        pid = db.execute('INSERT INTO people(display_name,homepage) VALUES(?,?)',(display_name,homepage)).lastrowid
        db.execute('INSERT INTO person_aliases(person_id,namespace,value,source_id) VALUES(?,?,?,?)',
                   (pid,namespace,str(identity),source_id))
    return pid


def source_info(db, sid):
    row=db.execute('SELECT * FROM data_sources WHERE id=?',(sid,)).fetchone()
    return dict(url=row['location'],collected_at=row['collected_at'],source_id=sid) if row else {}


def run_collection(db, stage, sid, callback):
    run=db.execute('INSERT INTO collection_status(stage,started_at,status,snapshot_id) VALUES(?,?,?,?)',
                   (stage,now(),'running',sid)).lastrowid
    db.commit()
    try:
        result=callback()
    except Exception as exc:
        with db:
            db.execute("UPDATE collection_status SET status='failed',finished_at=?,error=? WHERE id=?",(now(),str(exc),run))
        raise
    with db:
        db.execute('UPDATE collection_status SET status=?,finished_at=?,error=? WHERE id=?',
                   ('partial' if result.get('errors') else 'complete',now(),json.dumps(result.get('errors')) if result.get('errors') else None,run))
    return result
