import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import URLError
from arch_power import db
from arch_power.models import Package
from arch_power.network import Client,CollectionError
from arch_power.arch_collector import collect_arch
from arch_power.people_store import person


class Response:
    status=200
    def __init__(self,data,headers=None):
        self.body=json.dumps(data).encode() if not isinstance(data,bytes) else data
        self.headers=headers or {}
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,n):return self.body[:n]


class PeopleCollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.db=db.connect(Path(self.temp.name)/'state.db')
    def tearDown(self):
        self.db.close();self.temp.cleanup()

    def test_cache_and_failed_page_resume(self):
        calls=[]
        def fetch(req,timeout):
            calls.append(req.full_url)
            if req.full_url.endswith('2'):raise URLError('interrupted')
            return Response({'page':1})
        client=Client(self.db,opener=fetch,interval=0,retries=0)
        self.assertEqual(client.json('https://example.org/page1')[0],{'page':1})
        self.assertEqual(client.json('https://example.org/page1')[0],{'page':1})
        with self.assertRaises(CollectionError):client.json('https://example.org/page2')
        self.assertEqual(len(calls),2)
        resumed=Client(self.db,offline=True)
        self.assertEqual(resumed.json('https://example.org/page1')[0],{'page':1})
        with self.assertRaises(CollectionError):resumed.json('https://example.org/page2')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM network_requests WHERE error IS NOT NULL').fetchone()[0],1)

    def test_arch_pagination_and_roles_preserve_local_version(self):
        p=Package('lib','1',base='suite',repository='core',arch='any',origin='official_match',packager='Historic Builder')
        sid=db.save_snapshot(self.db,[p],[],'f',{'dbpath':'fixture'})
        rows=[dict(pkgname='lib',pkgbase='suite',repo='core',arch='any',pkgver='2',pkgrel='1',maintainers=['alice','bob'])]
        def fetch(req,timeout):
            page=int(req.full_url.split('=')[-1]);return Response(dict(valid=True,page=page,num_pages=2,results=rows if page==2 else []))
        result=collect_arch(self.db,[p],sid,Client(self.db,opener=fetch,interval=0))
        self.assertEqual(result['maintainers'],2)
        self.assertEqual(p.version,'1')
        roles=self.db.execute('SELECT role,metadata_json FROM person_packages').fetchall()
        self.assertEqual({r['role'] for r in roles},{'arch_maintainer'})
        self.assertEqual(json.loads(roles[0]['metadata_json'])['remote_version'],'2-1')
        self.assertEqual(db.load_snapshot(self.db,sid)[1][0].packager,'Historic Builder')

    def test_same_display_name_does_not_merge_accounts(self):
        with self.db:
            sid=self.db.execute('INSERT INTO data_sources VALUES(NULL,?,?,?,?)',('fixture','local',db.now(),'{}')).lastrowid
            a=person(self.db,'github_id','1','Same Name',None,sid)
            b=person(self.db,'github_id','2','Same Name',None,sid)
            c=person(self.db,'arch_username','same','Same Name',None,sid)
            self.assertEqual(person(self.db,'github_id','1','Renamed',None,sid),a)
        self.assertEqual(len({a,b,c}),3)


if __name__=='__main__':unittest.main()
