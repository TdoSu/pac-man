import json
import tempfile
import unittest
from pathlib import Path
from arch_power import db
from arch_power.models import Package
from arch_power.network import Client
from arch_power.upstream import identify,discover_projects,GitHubCollector,save_result,canonical_project
from test_people_collection import Response


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.db=db.connect(Path(self.temp.name)/'state.db')
    def tearDown(self):self.db.close();self.temp.cleanup()

    def test_url_normalization_and_split_project_dedup(self):
        self.assertEqual(identify('https://www.github.com/Org/Repo.git/wiki'),('github','https://github.com/org/repo'))
        self.assertEqual(identify('https://gitlab.com/team/sub/project/-/tree/main'),('gitlab','https://gitlab.com/team/sub/project'))
        self.assertIsNone(identify('https://example.org/homepage'))
        ps=[Package('a','1',base='suite',url='https://github.com/ORG/REPO',origin='official_match'),
            Package('b','1',base='suite',url='https://github.com/org/repo.git',origin='official_match'),
            Package('c','1',url='https://example.org/homepage/',origin='official_match')]
        sid=db.save_snapshot(self.db,ps,[],'x',{'dbpath':'fixture'})
        projects=discover_projects(self.db,ps,sid)
        self.assertEqual(len(projects),2)
        homepage=next(p for p in projects if p['canonical_url']=='urn:arch-pkgbase:c')
        self.assertIsNone(json.loads(homepage['metadata_json'])['repository_url'])
        self.assertEqual(self.db.execute('SELECT COUNT(DISTINCT project_id) FROM package_projects WHERE package_name IN (\'a\',\'b\')').fetchone()[0],1)

    def test_github_pagination_bot_exclusion_and_cache(self):
        calls=[]
        def opener(req,timeout):
            calls.append(req.full_url)
            if '/contributors?' not in req.full_url:
                return Response(dict(id=1,full_name='org/repo',html_url='https://github.com/org/repo'))
            if req.full_url.endswith('page=1'):
                return Response([dict(id=1,login='alice',type='User',contributions=6),dict(id=9,login='robot[bot]',type='Bot',contributions=100)],{'Link':'<https://api.github.com/next>; rel="next"'})
            return Response([dict(id=2,login='bob',type='User',contributions=2),dict(name='Unidentified',contributions=2)])
        client=Client(self.db,opener=opener,interval=0)
        result=GitHubCollector().collect('https://github.com/org/repo',client,3)
        self.assertTrue(result.complete)
        self.assertEqual(len(result.contributors),4)
        result2=GitHubCollector().collect('https://github.com/org/repo',client,3)
        self.assertEqual(len(calls),3)
        with self.db:pid=self.db.execute('INSERT INTO projects(canonical_url,metadata_json) VALUES(?,?)',('https://github.com/org/repo','{}')).lastrowid
        save_result(self.db,pid,result2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM person_projects').fetchone()[0],2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM excluded_accounts').fetchone()[0],1)
        metadata=json.loads(self.db.execute('SELECT metadata_json FROM upstream_collections').fetchone()[0])
        self.assertEqual(metadata['unknown_commits'],2)
        self.assertEqual(metadata['unknown_people'],1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM contributions').fetchone()[0],2)
        partial=GitHubCollector().collect('https://github.com/org/repo',client,1)
        self.assertFalse(partial.complete)
        self.assertFalse(save_result(self.db,pid,partial))
        self.assertEqual(self.db.execute('SELECT complete FROM upstream_collections').fetchone()[0],1)

    def test_manual_source_mapping_overrides_homepage(self):
        p=Package('gnu-lib','1',url='https://gnu.org/software/lib/',origin='official_match')
        sid=db.save_snapshot(self.db,[p],[],'x',{'dbpath':'fixture'})
        projects=discover_projects(self.db,[p],sid,dict(projects={'gnu-lib':{'repository':'https://example.org/git/lib.git'}}))
        meta=json.loads(projects[0]['metadata_json'])
        self.assertEqual(meta['platform'],'git')
        self.assertEqual(meta['discovery'],'manual_source_mapping')


if __name__=='__main__':unittest.main()
