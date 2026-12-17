import json
import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from weekly import report, wechat, xhs
from weekly.core import Batch, load, lock, save, update, CST, relevance, queries, number, weekly_end

END = date(2026, 12, 21)


class Tests(unittest.TestCase):
    def test_thursday_window(self):
        cutoff = date(2026, 12, 17)
        for day in range(17, 24):
            self.assertEqual(weekly_end(date(2026, 12, day)), cutoff)
        self.assertEqual(weekly_end(date(2027, 1, 1)), date(2026, 12, 31))
        batch = Batch("微信", load(), cutoff)
        self.assertEqual(batch.start, date(2026, 12, 10))
        self.assertEqual(Batch("微信", load(), date(2026, 12, 24)).start, batch.end)

    def test_branch_alias_and_multiple_subjects(self):
        cfg = load()
        branch = "浦发银行广州分行"
        cfg["keywords"] = [branch, "甲公司"]
        cfg["profiles"][branch] = {"queries": ["广分检索词"], "match": ["广分别名"]}
        for ch in ("微信", "小红书"):
            self.assertIn("广分检索词", queries(cfg, branch, ch))
            b = Batch(ch, cfg, END)
            self.assertEqual(list(b.subjects(["甲公司"], "甲公司与广分别名合作", "")), cfg["keywords"])
        self.assertEqual(relevance(cfg, branch, "浦发深圳分行，广州天气", ""), "待复核")
        self.assertEqual(relevance(cfg, branch, "广分检索词", ""), "待复核")

    @patch("weekly.xhs.time.sleep")
    def test_partial_search_still_checks_collected_notes(self, sleep):
        cfg = load()
        cfg["keywords"] = ["甲有限", "乙有限"]
        batch = Batch("小红书", cfg, END)
        stamp = int(datetime(2026, 12, 17, tzinfo=CST).timestamp())
        nid = f"{stamp:x}" + "0" * 16

        class Fake:
            calls = 0
            def call(self, method, args):
                if method == "search_feeds":
                    self.calls += 1
                    if self.calls > 1:
                        raise TimeoutError
                    return json.dumps({"feeds": [{"id": nid, "noteCard": {"displayTitle": "甲有限"}}]})
                return json.dumps({"data": {"note": {"title": "甲有限与乙有限", "time": stamp}}})

        xhs.collect(batch, Fake())
        self.assertEqual(batch.summary()["status"], "不完整")
        self.assertEqual(batch.details["成功"], 1)
        self.assertEqual(set(next(iter(batch.rows.values()))["matches"]), set(cfg["keywords"]))

    @patch("weekly.xhs.time.sleep")
    def test_detail_fallback(self, sleep):
        cfg = load()
        cfg["keywords"] = ["甲有限"]
        batch = Batch("小红书", cfg, END)
        stamp = int(datetime(2026, 12, 17, tzinfo=CST).timestamp())

        class Fake:
            def call(self, method, args):
                if method == "search_feeds":
                    return json.dumps({"feeds": [{"id": f"{stamp:x}{i:016x}", "noteCard": {
                        "displayTitle": "甲有限", "user": None, "interactInfo": None}} for i in range(5)]})
                raise TimeoutError

        xhs.collect(batch, Fake())
        self.assertEqual(batch.details, {"候选": 5, "成功": 0, "失败": 3, "跳过": 2})
        self.assertEqual(len(batch.rows), 5)
        self.assertTrue(all(report.group(row) == "待复核" for row in batch.rows.values()))
        self.assertEqual(batch.summary()["status"], "不完整")

    def test_wechat_zero(self):
        from importlib import import_module
        from unittest.mock import Mock
        reader = import_module("weixin-dev.wechat_monitor.collectors.wx_article").WechatArticleReader
        result = {}
        response = Mock(url="https://mp.weixin.qq.com/getappmsgext")
        response.text.return_value = '{"like_num":0,"read_num":0}'
        reader._make_stats_handler(result)(response)
        self.assertEqual(result, {"read_num": 0, "like_num": 0})

    @patch("weekly.xhs.time.sleep")
    def test_login_retry_only_on_transport_failure(self, sleep):
        with patch.object(xhs.Client, "rpc", return_value={"serverInfo": {"name": "xiaohongshu-mcp"}}):
            with patch.object(xhs.Client, "call", side_effect=[TimeoutError(), "已登录"]) as call:
                xhs.Client()
                self.assertEqual(call.call_count, 2)
            with patch.object(xhs.Client, "call", return_value="未登录") as call:
                with self.assertRaisesRegex(RuntimeError, "未登录"):
                    xhs.Client()
                self.assertEqual(call.call_count, 1)

    def test_weekly_command_without_network(self):
        import monitor
        def fake(batch, progress=None):
            for name, stats in batch.stats.items():
                for _ in range(stats["计划"]):
                    batch.record(name, 0)
                if progress:
                    progress(batch)

        with TemporaryDirectory() as tmp, patch.object(monitor, "ROOT", Path(tmp)), \
             patch("weekly.delivery.export",return_value=(None,{})), \
             patch.object(monitor, "now", return_value=datetime(2026, 12, 18, 10, tzinfo=CST)), \
             patch.object(wechat, "run", fake), patch.object(xhs, "run", fake), \
             patch("sys.argv", ["monitor.py", "run", "--weekly"]):
            self.assertEqual(monitor.main(), 0)
            folder, = (Path(tmp) / "reports" / "run").iterdir()
            status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["start"], status["end_exclusive"]), ("2026-12-10", "2026-12-17"))
            self.assertEqual(status["total"], 0)
            self.assertEqual(status["status"], "完成")
            for file in ("微信.json", "小红书.json", "config.json", "report.csv", "report.md", "report.json"):
                self.assertTrue((folder / file).is_file())

    def test_saved_keywords(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            save(path, load())
            self.assertEqual(update("set", ["测试 A", "测试 A"], path), ["测试 A"])
            update("add", ["广州"], path)
            self.assertEqual(load(path)["keywords"], ["测试 A", "广州"])
            update("remove", ["广州"], path)
            for action, terms in [("remove", ["测试 A"]), ("remove", ["深圳"]), ("set", [" "])]:
                with self.assertRaises(ValueError):
                    update(action, terms, path)
            self.assertEqual(load(path)["keywords"], ["测试 A"])
            with lock(path.with_suffix(".lock")), self.assertRaises(RuntimeError):
                update("set", ["广州"], path)

    def test_config(self):
        cfg = load()
        for ch in ["微信", "小红书"]:
            self.assertEqual(queries(cfg, "新增公司", ch), ["新增公司"])
            for k in cfg["keywords"]:
                self.assertIn(k, queries(cfg, k, ch))
        self.assertEqual(relevance(cfg, "浦发银行广州分行", "浦发广州", ""), "相关")
        self.assertIsNone(relevance(cfg, "浦发银行深圳分行", "浦发广州", ""))
        self.assertIsNone(relevance(cfg, "浦发银行深圳分行", "他行深圳分行", ""))
        self.assertEqual(number("1.2万+"), 12000)

    def test_dates(self):
        t = datetime(2027, 1, 1, 1, tzinfo=CST)
        for s in ("12月31日", "2小时前", "2026-12-31 20:00", "昨天"):
            self.assertEqual(str(wechat.pubday({"time_str": s}, t)), "2026-12-31")
        self.assertEqual(xhs.pubday(t.timestamp() * 1000), t.date())
        self.assertEqual(xhs.pubday(t.timestamp()), t.date())

    def test_filters(self):
        cfg = load()
        name = "新公司"
        b = Batch("微信", cfg, END)
        for i, (d, likes) in enumerate([(13, 50), (14, None), (15, 9), (20, 10), (21, 20)]):
            b.add(name, str(i), date(2026, 12, d), name, "", "", likes)
        self.assertEqual(list(b.rows), ["1", "3"])
        b.add(name, "4", None, name, "", "", 20)
        self.assertEqual(report.group(b.rows["4"]), "待复核")
        b.add(name, "5", b.start, name, "", name, None, official=True)
        self.assertEqual(report.group(b.rows["5"]), "疑似官方")

    def test_duplicate_and_partial(self):
        cfg = load()
        cfg["keywords"] = ["A银行", "B集团"]
        a, b = [Batch(ch, cfg, END, True) for ch in ("微信", "小红书")]
        for k in cfg["keywords"]:
            a.record(k, 1)
            a.add(k, "https://mp.weixin.qq.com/s/1", a.start, "=A银行|B集团", "投诉", "作者", 12)
        self.assertEqual(len(a.rows), 1)
        b.errors.append("未登录")
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "output"
            result = report.write([a, b], folder, "周报")
            self.assertEqual(result["status"], "不完整")
            self.assertEqual(result["total"], 1)
            self.assertIn("'=A银行", (folder / "report.csv").read_text(encoding="utf-8-sig"))
            self.assertIn("未登录", (folder / "report.md").read_text(encoding="utf-8"))
            self.assertEqual(len(json.loads((folder / "report.json").read_text(encoding="utf-8"))["items"][0]["matches"]), 2)

    def test_stream(self):
        msg = 'event: message\r\ndata: {"id":1}\r\n\r\ndata: {"id":2,"result":true}\r\n\r\n'
        self.assertTrue(xhs.parse_response(msg, 2)["result"])
        with self.assertRaises(RuntimeError):
            xhs.parse_response(msg, 3)

    @patch("weekly.xhs.time.sleep")
    def test_xhs_detail(self, sleep):
        cfg = load()
        cfg["keywords"] = ["华夏公司"]
        b = Batch("小红书", cfg, END)
        stamp = int(datetime(2026, 12, 17, tzinfo=CST).timestamp())
        nid = f"{stamp:x}" + "0" * 16

        class Fake:
            calls = 0

            def call(self, name, args):
                if name == "search_feeds":
                    return json.dumps({"feeds": [{"id": nid, "xsecToken": "sensitive",
                                        "noteCard": {"interactInfo": {"likedCount": "10"}}}]})
                self.calls += 1
                return json.dumps({"data": {"note": {"title": "华夏公司消息", "time": stamp * 1000}}})

        client = Fake()
        xhs.collect(b, client)
        self.assertEqual(client.calls, 1)
        self.assertEqual(len(b.rows), 1)
        self.assertNotIn("sensitive", str(b.rows))
        self.assertEqual(b.summary()["status"], "完成")


if __name__ == "__main__":
    unittest.main()
