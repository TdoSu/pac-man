import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from .models import Package


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(Path(__file__).with_name("schema.sql").read_text())
    with db:
        db.execute("INSERT OR IGNORE INTO raw_documents SELECT source_id,body,headers_json FROM http_cache")
    return db


def save_snapshot(db, packages, dependencies, fingerprint, metadata):
    with db:
        source = db.execute("INSERT INTO data_sources(kind,location,collected_at,metadata_json) VALUES(?,?,?,?)",
                            ("local_pacman", metadata["dbpath"], now(), json.dumps(metadata))).lastrowid
        sid = db.execute("INSERT INTO snapshots(collected_at,fingerprint,source_id,metadata_json) VALUES(?,?,?,?)",
                         (now(), fingerprint, source, json.dumps(metadata))).lastrowid
        db.executemany("INSERT INTO packages VALUES(?,?,?,?,?,?,?)",
                       [(sid, p.name, p.version, p.base, p.repository, p.origin, json.dumps(p.to_dict())) for p in packages])
        db.executemany("INSERT INTO package_dependencies(snapshot_id,package_name,kind,declaration,resolution,metadata_json) VALUES(?,?,?,?,?,?)",
                       [(sid, d["package"], d["kind"], d["declaration"], d["status"], json.dumps(d)) for d in dependencies])
    return sid


def load_snapshot(db, sid=None):
    row = db.execute("SELECT * FROM snapshots WHERE id=?", (sid,)).fetchone() if sid else db.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        raise RuntimeError("no snapshot; run collect local first")
    packages = [Package(**json.loads(r[0])) for r in db.execute("SELECT metadata_json FROM packages WHERE snapshot_id=? ORDER BY name", (row["id"],))]
    deps = [json.loads(r[0]) for r in db.execute("SELECT metadata_json FROM package_dependencies WHERE snapshot_id=? ORDER BY id", (row["id"],))]
    return dict(row), packages, deps


def save_analysis(db, sid, config, summary, scores, people_analysis=None):
    with db:
        aid = db.execute("INSERT INTO analysis_runs(snapshot_id,analyzed_at,config_json,summary_json) VALUES(?,?,?,?)",
                         (sid, now(), json.dumps(config), json.dumps(summary))).lastrowid
        db.executemany("INSERT INTO package_metrics VALUES(?,?,?,?)",
                       [(aid, n, row["score"], json.dumps(row)) for n, row in scores.items()])
        if people_analysis is not None:
            db.execute("INSERT INTO contributor_analyses VALUES(?,?)",(aid,json.dumps(people_analysis)))
            db.executemany('INSERT INTO entity_allocations(analysis_id,strategy,category,entity_id,project_id,package_name,share,metrics_json,evidence_json) VALUES(?,?,?,?,?,?,?,?,?)',
                [(aid,row['strategy'],row['category'],row['entity_id'],row['project_id'],row['package_name'],row['share'],json.dumps(row['metrics']),json.dumps(row['evidence']))
                 for row in people_analysis.get('layered',{}).get('ledger',[])])
    return aid


def load_analysis(db, aid=None):
    row = db.execute("SELECT * FROM analysis_runs WHERE id=?", (aid,)).fetchone() if aid else db.execute("SELECT * FROM analysis_runs ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        raise RuntimeError("no analysis; run analyze first")
    result = dict(row)
    result["config"] = json.loads(result.pop("config_json"))
    result["summary"] = json.loads(result.pop("summary_json"))
    result["scores"] = {r["name"]: json.loads(r["metrics_json"]) for r in db.execute("SELECT * FROM package_metrics WHERE analysis_id=?", (row["id"],))}
    people=db.execute("SELECT payload_json FROM contributor_analyses WHERE analysis_id=?",(row["id"],)).fetchone()
    if people:
        result["people_analysis"]=json.loads(people[0])
    return result
