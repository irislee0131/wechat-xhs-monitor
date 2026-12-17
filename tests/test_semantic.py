import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from weekly import semantic as s
from weekly.delivery import complete
from tests.test_delivery import healthy

def article():
    return dict(title='示例公司评级下调',body='公司表示已披露公告。',platform='微信',date='2026-12-10',
                basis='正文',matches={'示例公司':'相关','同城银行':'待复核'},excerpt='公司表示')

def response():
    return dict(relation='直接相关',tone='中性',level='L3',tags='信用评级下调',summary='报道评级变动',
                quote='示例公司评级下调',kind='公告',confidence='高',action='核实公告',event='评级下调')

class SemanticTests(unittest.TestCase):
    def test_extractive(self):
        d=s.material(article(),'示例公司')
        for bad in [dict(quote='证据不存在'),dict(level='L7'),dict(tags=''),dict(quote='')]:
            with self.assertRaises(ValueError):
                s.validate(dict(response(),**bad),d)
        self.assertEqual(s.validate(response(),d)['tone'],'中性')

    def test_no_transferred_risk(self):
        a=s.validate(dict(response(),relation='无关'),s.material(article(),'同城银行'))
        self.assertEqual((a['level'],a['tags'],a['tone']),('不适用','','无法判断'))

    def test_minimized(self):
        r=dict(article(),body='详见 https://example.org/test 13800138000',url='私有链接',author='作者')
        d=str(s.material(r,'公司'))
        for secret in ['example.org','13800138000','私有链接','作者']:
            self.assertNotIn(secret,d)
        self.assertEqual(s.material(dict(article(),body='',excerpt=''),'公司')['依据'],'仅标题')

    def test_cache_and_topics(self):
        def fake(d,*args):
            return s.validate(dict(response(),relation='直接相关' if d['主体']=='示例公司' else '无关'),d)
        with TemporaryDirectory() as temp,patch.object(s,'key',return_value='mock'),patch.object(s,'request',side_effect=fake) as call:
            r=article()
            self.assertEqual(s.analyze([r],Path(temp))['focus'],1)
            self.assertEqual(s.analyze([r],Path(temp))['success'],2)
            self.assertEqual(call.call_count,2)
            r['body']+='更正'
            s.analyze([r],Path(temp))
            self.assertEqual(call.call_count,4)

    def test_missing_key(self):
        with TemporaryDirectory() as temp,patch.object(s,'key',return_value=''):
            r=article()
            m=s.analyze([r],Path(temp))
            self.assertEqual(m['success'],0)
            self.assertEqual(r['ai']['示例公司']['level'],'未分析')
            self.assertFalse(complete(dict(healthy(),semantic=m)))

    def test_review_title(self):
        a=dict(response(),basis='仅标题',status='已分析')
        s.review([{'ai':{'公司':a}}])
        self.assertEqual(a['confidence'],'低')
        self.assertIn('材料有限',a['review'])
