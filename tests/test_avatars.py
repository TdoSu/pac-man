import base64
import tempfile
import unittest
from pathlib import Path
from arch_power import db
from arch_power.avatars import discover_avatars,collect_avatars,avatar_payload,image_type
from arch_power.network import Client,CollectionError
from arch_power.people_store import person
from test_people_collection import Response

PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/q9sAAAAASUVORK5CYII=')


class AvatarTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.db=db.connect(Path(self.temp.name)/'state.db')
    def tearDown(self):self.db.close();self.temp.cleanup()

    def test_only_observed_profile_url_is_cached_and_embedded(self):
        calls=[]
        def fetch(req,timeout):
            calls.append(req.full_url)
            if req.full_url.startswith('https://api.github.com'):
                return Response([dict(id=1,login='alice',avatar_url='https://avatars.githubusercontent.com/u/1?v=4'),
                                 dict(id=2,login='not-identified',avatar_url='https://avatars.githubusercontent.com/u/2?v=4')])
            return Response(PNG,{'Content-Type':'image/png'})
        client=Client(self.db,opener=fetch,interval=0)
        _,_,source=client.json('https://api.github.com/repos/a/b/contributors')
        with self.db:
            pid=person(self.db,'github_id','1','Alice',None,source)
            person(self.db,'arch_username','unknown-avatar','Arch Maintainer',None,source)
        self.assertEqual(discover_avatars(self.db),1)
        analysis={'config':{'weights':dict(package_count=15,direct_reverse=20,indirect_reverse=30,pagerank=35)}}
        result=collect_avatars(self.db,client,analysis,30)
        self.assertEqual(result['avatars_cached'],1)
        payload=avatar_payload(self.db)
        self.assertEqual(payload[str(pid)]['data'],'data:image/png;base64,'+base64.b64encode(PNG).decode())
        self.assertEqual(len(payload),1)
        # Offline reuse never calls the opener or contacts the photo service.
        offline=Client(self.db,offline=True)
        self.assertEqual(collect_avatars(self.db,offline,analysis)['network_requests'],0)
        self.assertEqual(len(calls),2)

    def test_html_and_svg_are_rejected_as_avatars(self):
        for body in (b'<svg onload="alert(1)"></svg>',b'<html>not an image</html>',b''):
            with self.assertRaises(CollectionError):image_type(body)
        self.assertEqual(image_type(PNG),'image/png')


if __name__=='__main__':unittest.main()
