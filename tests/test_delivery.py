import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from weekly import delivery


def healthy():
    return dict(mode="周报",status="完成",total=2,counts={"相关":2},
                start="2026-12-09",end_exclusive="2026-12-16",
                sources={k:dict(count=1,searches=1,planned=1,status="完成",errors=[],
                                keywords={"样例":{"搜索成功":1,"计划":1}},
                                details={"候选":1,"成功":1,"失败":0,"跳过":0})
                         for k in ("微信","小红书")})


class DeliveryTests(unittest.TestCase):
    @patch.object(delivery, "cli")
    def test_weekly_partial_requires_warning_and_analysis(self,cli):
        meta=dict(self.meta,status="不完整",end_exclusive="2026-12-17",start="2026-12-10",
                  semantic=dict(total=2,success=2,focus=1))
        with self.assertRaises(ValueError):
            delivery.send(self.book,meta,["--subject","无标记"],weekly=True)
        args=["--subject","【采集不完整·待复核】周报"]
        meta["semantic"]["success"]=1
        with self.assertRaises(ValueError):
            delivery.send(self.book,meta,args,weekly=True)
        cli.assert_not_called()
        meta["semantic"]["success"]=2
        cli.side_effect=[{"data":{"logged_in":True}},{"data":{"queued":True}}]
        delivery.send(self.book,meta,args,weekly=True)
        self.assertEqual(cli.call_count,2)

    @patch.object(delivery, "cli")
    def test_trial_rejects_other_attachments(self,cli):
        with self.assertRaises(ValueError):
            delivery.send(self.book,self.meta,[],trial=True)
        cli.assert_not_called()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.book = self.root / "周报.xlsx"
        self.book.write_bytes(b"workbook-fixture")
        self.meta = healthy()
        p = patch.object(delivery,"ROOT",self.root)
        p.start()
        self.addCleanup(p.stop)

    def test_only_complete(self):
        self.assertTrue(delivery.complete(self.meta))
        for mode in ["在线抽查","回放"]:
            self.assertFalse(delivery.complete(dict(self.meta,mode=mode)))
        self.meta["sources"]["微信"]["details"]["失败"] = 1
        self.assertFalse(delivery.complete(self.meta))
        self.meta = healthy()
        self.meta["sources"]["小红书"]["keywords"]["样例"]["搜索成功"] = 0
        self.assertFalse(delivery.complete(self.meta))

    @patch.object(delivery, "cli")
    def test_attachment_guard(self, cli):
        att={"filename":self.book.name,"content":base64.b64encode(self.book.read_bytes()).decode()}
        body={"to":[{"email":delivery.RECIPIENT}],"attachments":[att]}
        cli.return_value={"calls":[{"body":body}]}
        args=delivery.prepare(self.book,self.meta)
        self.assertIn(delivery.RECIPIENT,args)
        self.assertIn("--dry-run",cli.call_args.args[1])
        att["content"]="YQ=="
        with self.assertRaises(ValueError):
            delivery.prepare(self.book,self.meta)
        body["cc"]=[{"email":"someone@example.org"}]
        with self.assertRaises(ValueError):
            delivery.prepare(self.book,self.meta)

    @patch.object(delivery, "cli")
    def test_no_send_when_incomplete_or_logged_out(self,cli):
        with self.assertRaises(ValueError):
            delivery.send(self.book,dict(self.meta,status="不完整"),[])
        cli.assert_not_called()
        cli.return_value={"data":{"logged_in":False}}
        with self.assertRaises(RuntimeError):
            delivery.send(self.book,self.meta,[])
        self.assertEqual(cli.call_count,1)
        self.assertFalse(list(self.root.rglob("*.json")))

    @patch.object(delivery, "cli")
    def test_once_per_period(self,cli):
        cli.side_effect=[{"data":{"logged_in":True}},{"ok":True,"data":{"queued":True}}]
        delivery.send(self.book,self.meta,["message","+send"])
        with self.assertRaises(RuntimeError):
            delivery.send(self.book,self.meta,["message","+send"])
        self.assertEqual(cli.call_count,2)
        receipt,=self.root.rglob("*.json")
        self.assertEqual(json.loads(receipt.read_text(encoding='utf-8'))["status"],"已进入发送队列")

    @patch.object(delivery, "cli")
    def test_uncertain_stops_retry(self,cli):
        cli.side_effect=[{"data":{"logged_in":True}},TimeoutError()]
        with self.assertRaises(TimeoutError):
            delivery.send(self.book,self.meta,["message","+send"])
        with self.assertRaises(RuntimeError):
            delivery.send(self.book,self.meta,["message","+send"])
        self.assertEqual(cli.call_count,2)


if __name__ == "__main__":
    unittest.main()
