from datetime import date,datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from weekly import xhs,recheck
from weekly.core import Batch,CST,load

class ResumeTest(unittest.TestCase):
    def setUp(self):
        cfg=load()
        cfg['keywords']=['甲公司']
        self.b=Batch('小红书',cfg,date(2026,12,16))
    @patch('weekly.xhs.random.uniform',side_effect=lambda a,b:a)
    @patch('weekly.xhs.time.sleep')
    def test_spacing(self,sleep,rand):
        pace=xhs.Pacer()
        pace.wait('check_login_status')
        for _ in range(7): pace.wait('search_feeds')
        pace.wait('get_feed_detail')
        self.assertEqual([c.args[0] for c in sleep.call_args_list],[9]*5+[44,3])
    def test_checkpoint_and_resume(self):
        stamp=int(datetime(2026,12,12,tzinfo=CST).timestamp())
        nid=f'{stamp:x}'+'a'*16
        class Fake:
            history=[]
            def call(self,method,args):
                if method=='search_feeds':
                    sort=args['filters']['sort_by']
                    self.history.append(sort)
                    if sort=='最新': return '{"feeds":[]}'
                    return json.dumps(dict(feeds=[dict(id=nid,noteCard=dict(displayTitle='甲公司'),xsecToken='do-not-save')]))
                if len(self.history)==2: raise xhs.VerificationRequired('验证')
                return json.dumps(dict(data=dict(note=dict(title='甲公司',time=stamp))))
        client=Fake()
        checkpoints=[]
        with self.assertRaises(xhs.VerificationRequired):
            xhs.collect(self.b,client,lambda b:checkpoints.append(recheck.snapshot(b)))
        self.assertEqual(self.b.summary()['searches'],1)
        self.assertEqual(self.b.details['候选'],0)
        self.assertEqual(len(checkpoints),1)
        with TemporaryDirectory() as tmp,patch.object(xhs,'service'),patch.object(xhs,'Client',return_value=client):
            out=Path(tmp)/'snapshot.json'
            recheck.resume_notes(self.b,out)
            self.assertNotIn('do-not-save',out.read_text(encoding='utf8'))
            self.assertEqual(client.history,['最新','综合','综合'])
            self.assertEqual(self.b.summary()['status'],'完成')
    def test_stop_on_error(self):
        class Fail:
            calls=0
            def call(self,*args):
                self.calls+=1
                raise TimeoutError()
        client=Fail()
        xhs.collect(self.b,client)
        self.assertEqual(client.calls,1)
        self.assertEqual(self.b.summary()['searches'],0)
        self.assertTrue(self.b.errors)
