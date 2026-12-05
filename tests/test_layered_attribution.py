"""All entities/packages below are fictional; tests never read the local installation."""
import json
import tempfile
import unittest
from pathlib import Path
from arch_power import db
from arch_power.analysis import analyze
from arch_power.entities import apply_project_entities
from arch_power.models import Package
from arch_power.people_analysis import build_people_analysis
from arch_power.upstream import Contributor,UpstreamResult,discover_projects,save_result
from arch_power.scoring import METRICS


class LayeredAttributionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.db=db.connect(Path(self.temp.name)/'state.sqlite3')
        with self.db:self.source=self.db.execute('INSERT INTO data_sources VALUES(NULL,?,?,?,?)',('fictional','https://example.invalid/evidence',db.now(),'{}')).lastrowid
        self.packages=[Package('alpha','1',base='alpha',url='https://github.com/fictional/alpha',origin='official_match'),
                       Package('alpha-tools','1',base='alpha',url='https://github.com/fictional/alpha',origin='official_match'),
                       Package('beta','1',url='https://gitlab.com/fictional/beta',origin='official_match'),
                       Package('stray','1',origin='official_match'),
                       Package('portal-only','1',url='https://example.invalid',origin='official_match')]
        self.sid=db.save_snapshot(self.db,self.packages,[],'fictional',{'dbpath':'fictional'})
        self.projects=discover_projects(self.db,self.packages,self.sid)
        self.alpha=next(p['id'] for p in self.projects if p['canonical_url']=='https://github.com/fictional/alpha')
        self.beta=next(p['id'] for p in self.projects if p['canonical_url']=='https://gitlab.com/fictional/beta')
        save_result(self.db,self.alpha,UpstreamResult('https://github.com/fictional/alpha',[
            Contributor('github_id','1001','Fictional Alice',None,3,self.source),
            Contributor('github_id','1002','Fictional Bob',None,1,self.source)],True,self.source))
        save_result(self.db,self.beta,UpstreamResult('https://gitlab.com/fictional/beta',[
            Contributor('git_email','fictional-cara@example.invalid','Fictional Cara',None,5,self.source)],False,self.source))

    def tearDown(self):self.db.close();self.temp.cleanup()

    def build(self):
        cfg,summary,scores=analyze(self.packages,[])
        snapshot=db.load_snapshot(self.db,self.sid)[0]
        return build_people_analysis(self.db,snapshot,self.packages,[],scores,cfg),cfg,summary,scores

    def organization(self,identity='fictional-lab',share=.25,key='distinct-lab-work',roles=None):
        item=dict(id=identity,name='Fictional Lab',roles=roles or ['code_contributor'],
                  source='https://example.invalid/roles',basis='Fictional independent work evidence')
        if share is not None:
            item['allocation']=dict(project_share=share,basis='Fictional non-overlapping contribution share',
                evidence_url='https://example.invalid/ledger',non_overlapping=True,contribution_key=key)
        return item

    def assert_conserved(self,people):
        for strategy,layer in people['layered']['strategies'].items():
            for key in METRICS:
                self.assertAlmostEqual(sum(v[key] for v in layer['category_metrics'].values()),people['layered']['total_metrics'][key])
                self.assertAlmostEqual(sum(r['metric_mass'][key] for r in people['boards']['mixed'][strategy]['rows']),people['layered']['total_metrics'][key])
            for project in layer['project_ledgers'].values():
                for key in METRICS:
                    self.assertAlmostEqual(project['metrics'][key],project['person_metrics'][key]+project['organization_metrics'][key]+project['residual_metrics'][key])

    def test_partial_statistics_are_project_residual_not_unknown(self):
        people,_,_,_=self.build();layer=people['layered']['strategies']['commits']
        self.assertTrue(layer['comparison']['person_scores_preserved'])
        self.assertEqual(layer['category_metrics']['person']['package_count'],2)
        self.assertEqual(layer['category_metrics']['project_residual']['package_count'],1)
        self.assertEqual(layer['category_metrics']['package_residual']['package_count'],2)
        self.assertEqual(layer['category_metrics']['unknown']['package_count'],0)
        self.assertEqual(layer['project_ledgers'][str(self.beta)]['residual_share'],1)
        self.assertEqual(layer['comparison']['legacy_unassigned_metrics']['package_count'],3)
        self.assertEqual({r['entity_type'] for r in people['boards']['mixed']['commits']['rows']},{'Person','Collective','Package'})
        # Project collective attribution does not turn partial contributor collection into success.
        self.assertEqual(people['coverage']['complete_projects'],1)
        self.assertEqual(people['coverage']['partial_projects'],1)
        self.assertEqual(people['coverage']['identified_project_packages'],3)
        self.assert_conserved(people)

    def test_organization_uses_only_non_overlapping_residual(self):
        apply_project_entities(self.db,self.beta,{'organizations':[self.organization()]},self.source)
        people,_,_,_=self.build();project=people['layered']['strategies']['commits']['project_ledgers'][str(self.beta)]
        self.assertEqual(project['organization_metrics']['package_count'],.25)
        self.assertEqual(project['residual_metrics']['package_count'],.75)
        self.assertTrue(people['layered']['strategies']['commits']['comparison']['person_scores_preserved'])
        self.assertEqual(len(people['boards']['organizations']['commits']['rows']),1)
        self.assert_conserved(people)

    def test_complete_person_roster_cannot_be_double_counted_as_organization(self):
        apply_project_entities(self.db,self.alpha,{'organizations':[self.organization()]},self.source)
        people,_,_,_=self.build();layer=people['layered']['strategies']['commits']
        self.assertEqual(layer['category_metrics']['organization']['package_count'],0)
        self.assertTrue(layer['diagnostics'])
        self.assertEqual(layer['project_ledgers'][str(self.alpha)]['person_metrics']['package_count'],2)
        self.assert_conserved(people)

    def test_conflicting_claims_are_not_applied_first_come_first_served(self):
        apply_project_entities(self.db,self.beta,{'organizations':[self.organization('one',.6,'one'),self.organization('two',.6,'two')]},self.source)
        people,_,_,_=self.build();project=people['layered']['strategies']['commits']['project_ledgers'][str(self.beta)]
        self.assertEqual(project['organization_metrics']['package_count'],0)
        self.assertEqual(project['residual_metrics']['package_count'],1)
        self.assert_conserved(people)

    def test_funding_and_ownership_are_roles_not_weight_or_leadership(self):
        with self.assertRaises(ValueError):
            apply_project_entities(self.db,self.beta,{'organizations':[self.organization(roles=['sponsor'])]},self.source)
        apply_project_entities(self.db,self.beta,{'organizations':[self.organization(share=None,roles=['sponsor'])]},self.source)
        save_result(self.db,self.beta,UpstreamResult('https://gitlab.com/fictional/beta',[
            Contributor('github_id','1003','Fictional Owner',None,None,self.source,role='repository_owner')],False,self.source,
            {'overlay':True,'overlay_roles':['repository_owner']}))
        people,_,_,_=self.build()
        self.assertEqual(people['boards']['project_leadership']['commits']['rows'],[])
        self.assertEqual(len(people['boards']['organizations']['commits']['rows']),1)
        self.assertEqual(people['boards']['organizations']['commits']['rows'][0]['metric_mass']['package_count'],0)
        self.assertFalse(any(r['entity_type']=='Organization' for r in people['boards']['mixed']['commits']['rows']))

    def test_explicit_founder_leadership_is_independent_of_mixed_ledger(self):
        save_result(self.db,self.beta,UpstreamResult('https://gitlab.com/fictional/beta',[
            Contributor('github_id','1004','Fictional Founder',None,None,self.source,role='project_founder')],False,self.source,
            {'overlay':True,'overlay_roles':['project_founder']}))
        people,_,_,_=self.build()
        leadership=people['boards']['project_leadership']['commits']['rows']
        self.assertEqual(leadership[0]['name'],'Fictional Founder')
        self.assertEqual(leadership[0]['metric_mass']['package_count'],1)
        self.assertFalse(any(r['name']=='Fictional Founder' and r['metric_mass']['package_count'] for r in people['boards']['mixed']['commits']['rows']))
        self.assert_conserved(people)

    def test_same_package_multiple_project_links_and_entity_type_persistence(self):
        with self.db:self.db.execute('INSERT INTO package_projects VALUES(?,?,?,?)',(self.sid,'alpha',self.beta,self.source))
        people,cfg,summary,scores=self.build();self.assert_conserved(people)
        aid=db.save_analysis(self.db,self.sid,cfg,summary,scores,people)
        saved=db.load_analysis(self.db,aid)
        self.assertEqual(saved['people_analysis']['layered']['strategies']['commits']['fractions'],people['layered']['strategies']['commits']['fractions'])
        self.assertGreater(self.db.execute('SELECT COUNT(*) FROM entity_allocations WHERE analysis_id=?',(aid,)).fetchone()[0],0)
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual({r[0] for r in self.db.execute('SELECT DISTINCT entity_type FROM contribution_entities')},{'Person','Collective','Unknown'})

    def test_role_evidence_survives_contributor_refresh_and_counts_stay_isolated(self):
        founder=Contributor('github_id','1001','Fictional Alice',None,None,self.source,role='core_maintainer')
        save_result(self.db,self.alpha,UpstreamResult('https://github.com/fictional/alpha',[founder],False,self.source,
                    {'overlay':True,'overlay_roles':['core_maintainer'],'maintainers_complete':True}))
        save_result(self.db,self.alpha,UpstreamResult('https://github.com/fictional/alpha',[
                    Contributor('github_id','1001','Fictional Alice',None,3,self.source),
                    Contributor('github_id','1002','Fictional Bob',None,1,self.source)],True,self.source))
        people,_,_,_=self.build()
        self.assertEqual(len(people['boards']['project_leadership']['commits']['rows']),1)
        alice=next(r for r in people['boards']['upstream_contributor']['commits']['rows'] if r['name']=='Fictional Alice')
        self.assertEqual(alice['commits'],3)
        self.assertEqual(alice['metric_mass']['package_count'],1.5)
        self.assertTrue(people['boards']['upstream_maintainer']['commits']['rows'])
        self.assert_conserved(people)

    def test_explicit_identity_key_deduplicates_split_projects_without_a_repository(self):
        identity=dict(key='fictional-shared-upstream',name='Fictional Shared',basis='Explicit shared project identity',evidence_url='https://example.invalid/about')
        ps=[Package('one','1',origin='official_match'),Package('two','1',origin='official_match')]
        sid=db.save_snapshot(self.db,ps,[],'second-fictional',{'dbpath':'fictional'})
        projects=discover_projects(self.db,ps,sid,{'_source_id':self.source,'projects':{'one':{'project_identity':identity},'two':{'project_identity':identity}}})
        self.assertEqual(len(projects),1)

    def test_invalid_entity_config_is_validated_before_any_project_changes_commit(self):
        before=[tuple(r) for r in self.db.execute('SELECT * FROM package_projects ORDER BY package_name')]
        config={'_source_id':self.source,'projects':{'alpha':{'organizations':[self.organization()]},'beta':{'organizations':[self.organization(share=2)]}}}
        with self.assertRaises(ValueError):discover_projects(self.db,self.packages,self.sid,config)
        self.assertEqual([tuple(r) for r in self.db.execute('SELECT * FROM package_projects ORDER BY package_name')],before)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM organization_allocations').fetchone()[0],0)

    def test_explicit_project_identity_and_rule_removal(self):
        portal=next(p['id'] for p in self.projects if p['canonical_url']=='urn:arch-pkgbase:portal-only')
        manual={'project_identity':dict(key='fictional-project',name='Fictional Project',basis='Explicit public project identity',evidence_url='https://example.invalid/about')}
        # The identity evidence is normally saved by discover_projects from the same config.
        discover_projects(self.db,self.packages,self.sid,{'_source_id':self.source,'projects':{'portal-only':manual}})
        apply_project_entities(self.db,self.beta,{'organizations':[self.organization()]},self.source)
        apply_project_entities(self.db,self.beta,{'organizations':[]},self.source)
        people,_,_,_=self.build()
        self.assertEqual(people['coverage']['identified_project_packages'],4)
        self.assertEqual(people['layered']['strategies']['commits']['category_metrics']['organization']['package_count'],0)
        self.assert_conserved(people)


if __name__=='__main__':unittest.main()
