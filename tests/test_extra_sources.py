import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import urllib.request
from arch_power import db
from arch_power.extra_sources import ManualCollector,GitCollector,WindowAPICollector
from arch_power.network import Client,SafeRedirect,CollectionError
from arch_power.upstream import Contributor,UpstreamResult,save_result
from test_people_collection import Response


class ExtraSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.db=db.connect(Path(self.temp.name)/'state.db')
    def tearDown(self):self.db.close();self.temp.cleanup()

    def test_tokens_host_scoped_and_not_persisted(self):
        seen=[]
        def fetch(req,timeout):seen.append(dict(req.headers));return Response({'public':True})
        client=Client(self.db,opener=fetch,interval=0)
        with patch.dict(os.environ,{'ARCH_POWER_GITHUB_TOKEN':'SECRET_TOKEN_TEST','ARCH_POWER_GITLAB_TOKEN':'OTHER_SECRET_TEST'}):
            client.json('https://api.github.com/repos/a/b')
            client.json('https://archlinux.org/api/v1/packages/')
        self.assertIn('SECRET_TOKEN_TEST',str(seen[0]))
        self.assertNotIn('SECRET_TOKEN_TEST',str(seen[1]))
        for row in self.db.execute('SELECT metadata_json FROM data_sources'):
            self.assertNotIn('SECRET_TOKEN_TEST',row[0])
        request=urllib.request.Request('https://api.github.com/a',headers={'Authorization':'Bearer SECRET_TOKEN_TEST'})
        redirected=SafeRedirect().redirect_request(request,None,302,'',{},'https://example.org/a')
        self.assertNotIn('Authorization',redirected.headers)
        with self.assertRaises(CollectionError):client.get('https://api.github.com/a?access_token=secret')

    def test_authors_overlay_preserves_complete_contributor_statistics(self):
        client=Client(self.db,opener=lambda r,timeout:Response(b'Author One <one@example.org>\n'),interval=0)
        result=ManualCollector({'manual':{'files':[{'url':'https://example.org/AUTHORS','role':'upstream_author'}]}}).collect('https://example.org/git/repo.git',client)
        source=result.source_id
        with self.db:pid=self.db.execute('INSERT INTO projects(canonical_url,metadata_json) VALUES(?,?)',('https://example.org/git/repo.git','{}')).lastrowid
        save_result(self.db,pid,UpstreamResult('https://example.org/git/repo.git',[Contributor('github_id','1','Contributor',None,10,source)],True,source))
        save_result(self.db,pid,result)
        roles={r[0] for r in self.db.execute('SELECT role FROM person_projects')}
        self.assertEqual(roles,{'upstream_contributor','upstream_author'})
        self.assertEqual(self.db.execute('SELECT complete FROM upstream_collections').fetchone()[0],1)

    def test_recent_commit_pagination_and_identity(self):
        def fetch(req,timeout):
            if '/commits?' not in req.full_url:return Response({'id':1,'html_url':'https://github.com/a/b'})
            return Response([{'sha':'abc','author':{'id':2,'login':'alice','type':'User'},'commit':{'author':{'name':'Alice','email':'a@example.org','date':'2026-01-02T12:00:00Z'}}}])
        result=WindowAPICollector('github',('2026-01-01','2026-12-31')).collect('https://github.com/a/b',Client(self.db,opener=fetch,interval=0))
        self.assertTrue(result.complete)
        self.assertEqual(result.contributors[0].recent_commits,1)
        self.assertEqual(result.contributors[0].identity,'2')
        self.assertEqual(result.metadata['period_start'],'2026-01-01')

    def test_local_git_mailmap_counts_and_dates_without_cloning(self):
        root=Path(self.temp.name)/'git';root.mkdir()
        env=dict(os.environ,GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null',GIT_AUTHOR_NAME='Old Name',
                 GIT_AUTHOR_EMAIL='old@example.org',GIT_COMMITTER_NAME='Old Name',GIT_COMMITTER_EMAIL='old@example.org',
                 GIT_AUTHOR_DATE='2026-01-02T12:00:00+00:00',GIT_COMMITTER_DATE='2026-01-02T12:00:00+00:00')
        def git(*args):return subprocess.run(['git','-c','core.hooksPath=/dev/null','-C',str(root),*args],env=env,capture_output=True,check=True)
        git('init');(root/'file').write_text('fixture');(root/'.mailmap').write_text('Proper Name <proper@example.org> Old Name <old@example.org>\n')
        git('add','.');git('commit','-m','fixture history')
        collector=GitCollector({'manual':{'local_git':str(root)}})
        result=collector.collect('https://example.org/git/repo.git',Client(self.db,offline=True))
        self.assertTrue(result.complete)
        self.assertEqual(len(result.contributors),1)
        self.assertEqual(result.contributors[0].identity,'proper@example.org')
        self.assertEqual(result.contributors[0].commits,1)
        self.assertTrue(result.contributors[0].first_contribution.startswith('2026-01-02'))
        self.assertEqual(result.contributors[0].last_contribution,result.contributors[0].first_contribution)


if __name__=='__main__':unittest.main()
