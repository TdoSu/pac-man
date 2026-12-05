import contextlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from arch_power import db
from arch_power.analysis import analyze
from arch_power.cli import main
from arch_power.local import classify, fingerprint, load_local, parse_desc
from arch_power.report import render, safe_json
from arch_power.models import Package


def desc(data):
    return "\n\n".join('%'+key+'%\n'+'\n'.join(value if isinstance(value,list) else [str(value)]) for key,value in data.items())+'\n'


class LocalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "local/app-1").mkdir(parents=True)
        (self.root / "sync").mkdir()
        self.data = dict(NAME="app", VERSION="1-1", BASE="suite", ARCH="any", PACKAGER="Fictional Builder",
                         BUILDDATE="123", SIZE="100", REASON="1", INSTALLDATE="456", DESC="Example app",
                         URL="https://example.invalid", DEPENDS=["lib>=1"], OPTDEPENDS=["helper: optional"], PROVIDES=["tool=1"])
        (self.root / "local/app-1/desc").write_text(desc(self.data))
        self.sync = self.data | {"ISIZE":"100"}
        self.write_sync()

    def tearDown(self):
        self.tmp.cleanup()

    def write_sync(self, repo="core"):
        payload=desc(self.sync).encode()
        with tarfile.open(self.root / f"sync/{repo}.db", "w:gz") as tar:
            entry=tarfile.TarInfo("app-1/desc")
            entry.size=len(payload)
            tar.addfile(entry, io.BytesIO(payload))

    def test_fields_and_exact_origin_match(self):
        packages=load_local(self.root)
        p=packages[0]
        self.assertEqual(p.version,"1-1")
        self.assertEqual(p.dependencies,["lib>=1"])
        self.assertEqual(p.optional_dependencies,["helper: optional"])
        self.assertEqual((p.base,p.reason,p.install_date,p.size),("suite",1,456,100))
        sources=classify(packages,self.root)
        self.assertEqual(p.origin,"official_match")
        self.assertEqual(p.repository,"core")
        self.assertEqual(len(sources),1)
        self.assertEqual(len(sources[0]["sha256"]),64)

    def test_remote_version_never_replaces_local(self):
        self.sync["VERSION"]="2-1"
        self.write_sync()
        packages=load_local(self.root)
        classify(packages,self.root)
        self.assertEqual(packages[0].version,"1-1")
        self.assertEqual(packages[0].origin,"unknown")
        self.assertIsNone(packages[0].repository)

    def test_third_party_repo_and_missing_cache_not_trusted(self):
        (self.root / "sync/core.db").unlink()
        self.write_sync("custom")
        p=load_local(self.root)
        self.assertEqual(classify(p,self.root),[])
        self.assertEqual(p[0].origin,"unknown")

    def test_reclassification_does_not_keep_stale_official_state(self):
        packages=load_local(self.root)
        classify(packages,self.root)
        self.assertEqual(packages[0].origin,"official_match")
        self.sync["VERSION"]="9-1"
        self.write_sync()
        classify(packages,self.root)
        self.assertEqual(packages[0].origin,"unknown")
        self.assertIsNone(packages[0].repository)

    def test_same_version_different_packager_is_unknown(self):
        self.sync["PACKAGER"]="Other Builder"
        self.write_sync()
        p=load_local(self.root)
        classify(p,self.root)
        self.assertEqual(p[0].origin,"unknown")

    def test_fingerprint_detects_local_and_sync_changes(self):
        initial=fingerprint(self.root,("core",))
        self.assertEqual(initial,fingerprint(self.root,("core",)))
        self.sync["VERSION"]="2"
        self.write_sync()
        changed=fingerprint(self.root,("core",))
        self.assertNotEqual(initial,changed)
        path=self.root/"local/app-1/desc"
        path.write_text(path.read_text()+"\n%EXTRA%\nx\n")
        self.assertNotEqual(changed,fingerprint(self.root,("core",)))


class StorageTests(unittest.TestCase):
    def test_snapshot_round_trip_and_history(self):
        with tempfile.TemporaryDirectory() as td:
            connection=db.connect(Path(td)/"state.db")
            p=Package("fixture", "1", origin="official_match", dependencies=["lib"])
            metadata={"dbpath":"fixture-only", "sync_sources":[]}
            sid=db.save_snapshot(connection,[p],[],"digest",metadata)
            p.version="2"
            sid2=db.save_snapshot(connection,[p],[],"digest2",metadata)
            self.assertEqual(db.load_snapshot(connection,sid)[1][0].version,"1")
            self.assertEqual(db.load_snapshot(connection)[0]["id"],sid2)
            config,summary,scores=analyze([p],[])
            aid=db.save_analysis(connection,sid2,config,summary,scores)
            saved=db.load_analysis(connection,aid)
            self.assertEqual(saved["scores"]["fixture"]["raw"]["pagerank"],1)
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(),[])
            connection.close()

    def test_failures_are_recorded_without_partial_snapshot(self):
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stderr(io.StringIO()):
            path=Path(td)/"state.db"
            result=main(["collect","local","--db",str(path),"--dbpath",str(Path(td)/"missing")])
            self.assertEqual(result,1)
            conn=db.connect(path)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0],0)
            row=conn.execute("SELECT * FROM collection_status").fetchone()
            self.assertEqual(row["status"],"failed")
            self.assertIn("missing",row["error"])
            conn.close()

    def test_report_stays_on_selected_analysis_and_rejects_implicit_stale(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"state.db"
            connection=db.connect(path)
            p=Package("a","1",origin="official_match")
            sid=db.save_snapshot(connection,[p],[],"1",{"dbpath":"fixture","sync_sources":[]})
            cfg,summary,scores=analyze([p],[])
            aid=db.save_analysis(connection,sid,cfg,summary,scores)
            db.save_snapshot(connection,[p],[],"2",{"dbpath":"fixture","sync_sources":[]})
            connection.close()
            output=Path(td)/"index.html"
            with contextlib.redirect_stderr(io.StringIO()),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["report","--db",str(path),"--output",str(output)]),1)
                self.assertEqual(main(["report","--db",str(path),"--analysis",str(aid),"--output",str(output)]),0)
            self.assertTrue(output.exists())

    def test_html_data_cannot_close_script_or_inject_markup(self):
        malicious='</script><img src=x onerror=alert(1)>&\u2028'
        encoded=safe_json({"value":malicious})
        self.assertNotIn("<",encoded)
        self.assertEqual(json.loads(encoded)["value"],malicious)
        with tempfile.TemporaryDirectory() as td:
            p=Package(malicious,"1",description=malicious,origin="official_match")
            cfg,summary,scores=analyze([p],[])
            snapshot={"id":1,"collected_at":"test","metadata_json":"{\"sync_sources\":[]}"}
            analysis={"config":cfg,"summary":summary,"scores":scores}
            output=render(Path(td)/"index.html",snapshot,[p],[],analysis)
            html=output.read_text()
            self.assertNotIn(malicious,html)
            self.assertNotIn("/*REPORT_DATA*/null",html)
            self.assertIn("connect-src 'none'",html)
            self.assertNotIn('src="https://',html)


if __name__=="__main__":
    unittest.main()
