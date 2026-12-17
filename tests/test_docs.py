"""文档与实际发送的两段提示词、风险正则和相对链接保持一致。"""
import re
import unittest
from weekly import semantic,events,rules
from weekly.core import ROOT

class DocumentationTests(unittest.TestCase):
    def test_prompts(self):
        doc=(ROOT/'DOC'/'03-提示词与输入输出.md').read_text(encoding='utf8')
        blocks=re.findall(r'~~~text\n(.*?)\n~~~',doc,re.S)
        self.assertEqual(blocks,[semantic.PROMPT,events.PROMPT,rules.RISK.pattern])

    def test_links(self):
        for path in [ROOT/'README.md',*(ROOT/'DOC').glob('*.md')]:
            for url in re.findall(r'\]\(([^)]+)\)',path.read_text(encoding='utf8')):
                if '://' not in url and not url.startswith('#'):
                    self.assertTrue((path.parent/url.split('#')[0]).exists(),(path,url))
