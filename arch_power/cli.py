import argparse
import json
import sys
from pathlib import Path
from . import __version__
from . import db as storage
from .local import OFFICIAL_REPOS, classify, fingerprint, load_local
from .alpm import NativeMatcher
from .dependencies import resolve
from .analysis import analyze
from .scoring import PRESETS


def emit(value):
    print(json.dumps(value, indent=2, ensure_ascii=False))


def collect(db, args):
    started = storage.now()
    run = db.execute("INSERT INTO collection_status(stage,started_at,status) VALUES(?,?,?)",
                     ("local", started, "running")).lastrowid
    db.commit()
    try:
        repos = tuple(args.repos.split(",")) if args.repos else OFFICIAL_REPOS
        if not set(repos) <= set(OFFICIAL_REPOS):
            raise ValueError("--repos accepts official Arch repository names only")
        before = fingerprint(args.dbpath, repos)
        cached = db.execute("SELECT id FROM snapshots WHERE fingerprint=? ORDER BY id DESC LIMIT 1", (before,)).fetchone()
        if cached and not args.force:
            sid, reused = cached[0], True
        else:
            packages = load_local(args.dbpath)
            sources = classify(packages, args.dbpath, repos)
            matcher = NativeMatcher(args.dbpath, packages)
            try:
                dependencies = resolve(packages, matcher)
            finally:
                matcher.close()
            if fingerprint(args.dbpath, repos) != before:
                raise RuntimeError("pacman databases changed during collection; retry after pacman finishes")
            metadata = dict(dbpath=str(Path(args.dbpath).resolve()), sync_sources=sources,
                            origin_policy="exact metadata match against trusted local official sync caches; not cryptographic provenance",
                            matcher="libalpm single-candidate find_satisfier", network_requests=0)
            sid = storage.save_snapshot(db, packages, dependencies, before, metadata)
            reused = False
        with db:
            db.execute("UPDATE collection_status SET status='complete',finished_at=?,snapshot_id=? WHERE id=?",
                       (storage.now(), sid, run))
        emit(dict(snapshot_id=sid, reused=reused, network_requests=0))
    except Exception as exc:
        with db:
            db.execute("UPDATE collection_status SET status='failed',finished_at=?,error=? WHERE id=?",
                       (storage.now(), str(exc), run))
        raise


def parser():
    root = argparse.ArgumentParser(description="Who Powers My Arch — offline package and people analysis")
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument("--db", default="data/arch-power.sqlite3", help="SQLite file (default: data/arch-power.sqlite3)")
    commands = root.add_subparsers(dest="command", required=True)
    collecting = commands.add_parser("collect")
    stages = collecting.add_subparsers(dest="stage", required=True)
    local = stages.add_parser("local", help="read local pacman databases; no network or root")
    local.add_argument("--dbpath", default="/var/lib/pacman")
    local.add_argument("--repos", help="comma-separated trusted official sync databases to include")
    local.add_argument("--force", action="store_true", help="create a new snapshot even when unchanged")
    arch = stages.add_parser("arch", help="collect current official Arch maintainers and packaging evidence")
    upstream = stages.add_parser("upstream", help="collect public upstream contributor records")
    avatars=stages.add_parser("avatars",help="cache observed public profile photos for offline reports")
    avatars.add_argument("--limit",type=int,default=30)
    for remote in (arch,upstream,avatars):
        remote.add_argument('--snapshot',type=int)
        remote.add_argument('--offline',action='store_true')
        remote.add_argument('--refresh',action='store_true')
        remote.add_argument('--timeout',type=float,default=15)
        remote.add_argument('--retries',type=int,default=2)
        remote.add_argument('--max-requests',type=int,default=200 if remote is arch else 45)
        remote.add_argument('--config',type=Path)
    arch.add_argument('--packaging-limit',type=int,default=3,help='pkgbase repositories to collect; 0 skips GitLab')
    upstream.add_argument('--max-projects',type=int,default=10)
    upstream.add_argument('--max-pages',type=int,default=3)
    upstream.add_argument('--priority',choices=('importance','missing','partial','stale'),default='missing')
    upstream.add_argument('--project',help='collect exactly one linked canonical project URL')
    upstream.add_argument('--deep-git',action='store_true',help='explicitly enable Git history download for --project only')
    upstream.add_argument('--since',help='ISO date, e.g. 2025-12-05; collect bounded commit history')
    upstream.add_argument('--until',help='ISO date, e.g. 2026-12-05')
    upstream.add_argument('--discover-only',action='store_true',help='identify projects locally without network')
    identity=commands.add_parser('identity',help='auditable and reversible explicit identity links')
    identity.add_argument('action',choices=('import','revoke','list'))
    identity.add_argument('--config',type=Path)
    identity.add_argument('--mailmap',type=Path)
    identity.add_argument('--mapping-id',type=int)
    analysis = commands.add_parser("analyze", help="analyze saved snapshot entirely offline")
    analysis.add_argument("--snapshot", type=int)
    analysis.add_argument("--include-optional", action="store_true")
    analysis.add_argument("--preset", choices=PRESETS, default="Balanced")
    analysis.add_argument("--explicit-boost", type=float, default=1)
    analysis.add_argument("--usage", type=Path, help="JSON mapping of official installed names to positive usage multipliers")
    analysis.add_argument('--allocation',choices=('equal','commits','recent','maintainer'),default='commits')
    analysis.add_argument('--since')
    analysis.add_argument('--until')
    report = commands.add_parser("report", help="generate standalone file:// HTML")
    report.add_argument("--analysis", type=int)
    report.add_argument("--output", type=Path, default=None)
    report.add_argument("--demo", action="store_true", help="generate the explicitly fictional contributor UI without reading local data")
    report.add_argument("--view",choices=("upstream_contributor","upstream_maintainer","arch_maintainer","packager","packaging_contributor","projects","packages","mixed","organizations","project_leadership","project_leaderboard"))
    status = commands.add_parser("status")
    for leaf in (local, arch, upstream, avatars, identity, analysis, report, status):
        leaf.add_argument("--db", default=argparse.SUPPRESS, help="SQLite file")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    db = None
    try:
        if args.command == "report" and args.demo:
            from .report import render_demo
            output = render_demo(args.output or Path("reports/demo.html"))
            emit(dict(report=str(output.resolve()), demo=True))
            return 0
        db = storage.connect(args.db)
        if args.command == "collect":
            if args.stage=='local':
                collect(db,args)
            else:
                collect_remote(db,args)
        elif args.command=='identity':
            from .identity import add_mappings,import_mailmap,revoke
            from .config import load_config,config_source
            if args.action=='list':
                emit([dict(r) for r in db.execute('SELECT * FROM identity_mappings ORDER BY id')])
            elif args.action=='revoke':
                if args.mapping_id is None:raise ValueError('--mapping-id required')
                revoke(db,args.mapping_id);emit(dict(revoked=args.mapping_id))
            else:
                if not args.config and not args.mailmap:raise ValueError('identity import requires --config or --mailmap')
                cfg,_=load_config(args.config)
                source=config_source(db,cfg)
                ids=add_mappings(db,cfg.get('identities',[]),source)
                if args.mailmap:ids+=import_mailmap(db,args.mailmap,source)
                emit(dict(mapping_ids=ids))
        elif args.command == "analyze":
            snapshot, packages, deps = storage.load_snapshot(db, args.snapshot)
            usage = json.loads(args.usage.read_text()) if args.usage else None
            if usage is not None and not isinstance(usage, dict):
                raise ValueError("usage JSON must be an object")
            config, summary, scores = analyze(packages, deps, args.include_optional, args.preset, args.explicit_boost, usage)
            from .people_analysis import build_people_analysis
            window=date_window(args.since,args.until)
            if args.allocation=='recent' and not window:raise ValueError('recent allocation requires --since and --until matching collected history')
            config.update(allocation=args.allocation,window=window)
            people=build_people_analysis(db,snapshot,packages,deps,scores,config,args.allocation,window)
            summary['layered_coverage']=people['layered']['strategies'][args.allocation]['fractions']
            summary.update(people_coverage=summary['layered_coverage']['person'],
                           person_weight_coverage=summary['layered_coverage']['person'],
                           arch_maintainer_package_coverage=people['coverage']['arch_maintainer_packages']/summary['included'] if summary['included'] else None,
                           project_count=people['coverage']['projects'],recognized_people=people['coverage']['recognized_people'])
            aid = storage.save_analysis(db, snapshot["id"], config, summary, scores,people)
            emit(dict(analysis_id=aid, snapshot_id=snapshot["id"], **summary))
        elif args.command == "report":
            from .report import render
            analysis = storage.load_analysis(db, args.analysis)
            if args.analysis is None:
                latest = db.execute("SELECT MAX(id) FROM snapshots").fetchone()[0]
                if latest != analysis["snapshot_id"]:
                    raise RuntimeError("latest snapshot has no latest analysis; run analyze or select --analysis explicitly")
            snapshot, packages, deps = storage.load_snapshot(db, analysis["snapshot_id"])
            failures = [dict(r) for r in db.execute("SELECT * FROM collection_status WHERE status != 'complete' ORDER BY id DESC LIMIT 20")]
            output = args.output or Path("reports/index.html")
            render(output, snapshot, packages, deps, analysis, failures,view=args.view)
            emit(dict(report=str(output.resolve()), snapshot_id=snapshot["id"], analysis_id=analysis["id"]))
        elif args.command == "status":
            tables = ("snapshots", "packages", "analysis_runs", "data_sources", "people", "projects", "contributions")
            counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
            latest = db.execute("SELECT id,collected_at,metadata_json FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
            runs = [dict(r) for r in db.execute("SELECT * FROM collection_status ORDER BY id DESC LIMIT 10")]
            emit(dict(phase=2, database=str(Path(args.db).resolve()), historical_row_counts=counts,
                      latest_snapshot=dict(latest) if latest else None, collection_status=runs))
        return 0
    except (RuntimeError, ValueError, OSError, TypeError, storage.sqlite3.Error) as exc:
        print(f"arch-power: {exc}", file=sys.stderr)
        return 1
    finally:
        if db:
            db.close()


def date_window(since,until):
    from datetime import date
    if bool(since)!=bool(until):raise ValueError('--since and --until must be provided together')
    if not since:return None
    a,b=date.fromisoformat(since),date.fromisoformat(until)
    if a>b:raise ValueError('--since must not follow --until')
    return (a.isoformat(),b.isoformat())


def collect_remote(db,args):
    from .network import Client
    from .config import load_config,config_source
    from .people_store import run_collection
    from .identity import add_mappings,import_mailmap
    snapshot,packages,deps=storage.load_snapshot(db,args.snapshot)
    cfg,_=load_config(args.config)
    if cfg:
        cfg['_source_id']=config_source(db,cfg)
        add_mappings(db,cfg.get('identities',[]),cfg['_source_id'])
        for path in cfg.get('mailmap_files',[]):import_mailmap(db,path,cfg['_source_id'])
    if args.timeout<=0 or args.retries<0 or args.max_requests<0:raise ValueError('invalid network limits')
    client=Client(db,offline=args.offline,refresh=args.refresh,timeout=args.timeout,retries=args.retries,max_requests=args.max_requests)
    try:
        scores=storage.load_analysis(db)['scores']
    except RuntimeError:scores={}
    packages=sorted(packages,key=lambda p:-scores.get(p.name,{}).get('score',0))
    progress=lambda m:print(m,file=sys.stderr,flush=True)
    def work():
        if args.stage=='avatars':
            from .avatars import collect_avatars
            if args.limit<0:raise ValueError('avatar limit must be nonnegative')
            return collect_avatars(db,client,storage.load_analysis(db),args.limit,progress)
        if args.stage=='arch':
            from .arch_collector import collect_arch,collect_packaging
            if args.packaging_limit<0:raise ValueError('packaging limit must be nonnegative')
            result=collect_arch(db,packages,snapshot['id'],client,progress)
            extra=collect_packaging(db,packages,snapshot['id'],client,args.packaging_limit,progress)
            result.update(packaging_collected=extra['packaging_collected'],network_requests=client.requests)
            result['errors']+=extra['errors']
            return result
        from .upstream import collect_upstream,discover_projects
        if args.max_projects<0 or args.max_pages<=0:raise ValueError('invalid project/page limits')
        if args.deep_git and not args.project:raise ValueError('--deep-git requires --project; automatic full-history clones are disabled')
        cfg['_window']=date_window(args.since,args.until)
        cfg['_deep_git']=args.deep_git
        if args.discover_only:
            return dict(projects=len(discover_projects(db,packages,snapshot['id'],cfg)),network_requests=0,errors=[])
        return collect_upstream(db,packages,snapshot['id'],client,args.max_projects,args.max_pages,scores,progress,
                                cfg,args.priority,args.project)
    emit(run_collection(db,args.stage,snapshot['id'],work))
