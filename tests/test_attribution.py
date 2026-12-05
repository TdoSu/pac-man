import json
import tempfile
import unittest
from pathlib import Path
from arch_power import db
from arch_power.analysis import analyze
from arch_power.identity import add_mappings,resolution,revoke,import_mailmap
from arch_power.models import Package
from arch_power.people_analysis import distribution,build_people_analysis
from arch_power.people_store import person
from arch_power.upstream import discover_projects,save_result,UpstreamResult,Contributor


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.db=db.connect(Path(self.temp.name)/'state.db')
        with self.db:self.source=self.db.execute('INSERT INTO data_sources VALUES(NULL,?,?,?,?)',('fixture','local',db.now(),'{}')).lastrowid
    def tearDown(self):self.db.close();self.temp.cleanup()

    def test_distribution_strategies_and_unknown_mass(self):
        roster={1:dict(commits=3,recent_commits=1,roles=['upstream_maintainer']),2:dict(commits=1,recent_commits=3,roles=['upstream_contributor'])}
        self.assertEqual(distribution(roster,True,'equal'),({1:.5,2:.5},0))
        self.assertEqual(distribution(roster,True,'commits'),({1:.75,2:.25},0))
        self.assertEqual(distribution(roster,False,'commits'),({},1))
        shares,unknown=distribution(roster,True,'commits',unknown_commits=4)
        self.assertEqual(shares,{1:.375,2:.125});self.assertEqual(unknown,.5)
        shares,unknown=distribution(roster,True,'equal',unknown_people=2)
        self.assertEqual(shares,{1:.25,2:.25});self.assertEqual(unknown,.5)
        self.assertEqual(distribution(roster,True,'recent'),({},1))
        self.assertEqual(distribution(roster,True,'recent',period=('2025-01-01','2025-12-31'),window=('2025-01-01','2025-12-31')),({1:.25,2:.75},0))
        self.assertEqual(distribution(roster,False,'maintainer',maintainers_complete=True),({1:1},0))

    def test_identity_mapping_reversible_and_cycle_rejected(self):
        with self.db:
            a=person(self.db,'github_id','1','Alice',None,self.source)
            b=person(self.db,'git_email','a@example.org','A',None,self.source)
        ids=add_mappings(self.db,[dict(canonical='github_id:1',aliases=['git_email:a@example.org'])],self.source)
        self.assertEqual(resolution(self.db)[b],a)
        with self.assertRaises(ValueError):
            add_mappings(self.db,[dict(canonical='git_email:a@example.org',aliases=['github_id:1'])],self.source)
        self.assertEqual(resolution(self.db)[b],a)
        revoke(self.db,ids[0]);self.assertEqual(resolution(self.db)[b],b)
        path=Path(self.temp.name)/'.mailmap';path.write_text('Alice <a@example.org> Old <old@example.org>\n')
        import_mailmap(self.db,path,self.source)
        old=self.db.execute('SELECT person_id FROM person_aliases WHERE value=?',('old@example.org',)).fetchone()[0]
        self.assertEqual(resolution(self.db)[old],b)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM person_aliases').fetchone()[0],3)

    def test_split_packages_preserve_system_weight_without_roster_duplication(self):
        packages=[Package('a','1',origin='official_match',url='https://github.com/org/repo'),Package('b','1',origin='official_match',url='https://github.com/org/repo')]
        sid=db.save_snapshot(self.db,packages,[],'x',{'dbpath':'fixture'})
        project=discover_projects(self.db,packages,sid)[0]
        save_result(self.db,project['id'],UpstreamResult(project['canonical_url'],[Contributor('github_id','1','Alice',None,3,self.source),Contributor('github_id','2','Bob',None,1,self.source)],True,self.source))
        cfg,_,scores=analyze(packages,[])
        snapshot=db.load_snapshot(self.db,sid)[0]
        result=build_people_analysis(self.db,snapshot,packages,[],scores,cfg)
        board=result['boards']['upstream_contributor']['commits']
        self.assertEqual(len(board['rows']),2)
        alice=next(r for r in board['rows'] if r['name']=='Alice')
        self.assertEqual(alice['metric_mass']['package_count'],1.5)
        self.assertEqual(alice['related'],2)
        self.assertEqual(alice['project_count'],1)
        self.assertEqual(alice['commits'],3)
        self.assertEqual(board['unknown_metrics']['package_count'],0)
        for key,total in board['total_metrics'].items():
            self.assertAlmostEqual(sum(r['metric_mass'][key] for r in board['rows'])+board['unknown_metrics'][key],total)


if __name__=='__main__':unittest.main()
