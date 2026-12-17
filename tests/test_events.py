import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from weekly import events

def data():
    return [dict(title='公告',date='2026-12-12',ai={n:dict(level=level,status='已分析',basis='正文',event='公告',summary='报道',quote='公告') for n in ('甲','乙')}) for level in ('L1','L3')]
class EventTests(unittest.TestCase):
    def test_scope(self):
        for ids in [[0,0],[0,1],[0,False]]:
            with self.assertRaises(ValueError):
                events.parse(dict(groups=[dict(ids=ids,title='事件',summary='摘要')]),dict(文章=[dict(id=0),dict(id=2)]))
    def test_partial(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(events.ds,'key',return_value=''):
            out=events.consolidate(data(),Path(tmp))
            self.assertEqual((out['failed'],len(out['groups'])),(2,4))
    def test_groups(self):
        def request(d,*args,**kwargs):
            return kwargs['parser'](dict(groups=[dict(ids=[a['id'] for a in d['文章']],title='同一事项',summary='同一报道',extra='')]),d)
        with tempfile.TemporaryDirectory() as tmp,patch.object(events.ds,'key',return_value='test'),patch.object(events.ds,'request',side_effect=request) as call:
            for _ in range(2):
                out=events.consolidate(data(),Path(tmp))
                self.assertEqual(out['focus'],2)
                self.assertEqual([g['ids'] for g in out['groups']],[[2,0],[3,1]])
            self.assertEqual(call.call_count,2)
