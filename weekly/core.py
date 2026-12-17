import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .rules import RISK, queries, relevance

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "monitor.json"
CST = timezone(timedelta(hours=8))


def now():
    return datetime.now(CST)


def weekly_end(today):
    """最近的周四零点为不含当天的右边界，周五等补跑也使用同一窗口。"""
    return today - timedelta(days=(today.weekday() - 3) % 7)


def unique(words):
    if not isinstance(words, list) or not all(
        isinstance(w, str) and w.strip() and w.isprintable() for w in words
    ):
        raise ValueError("关键词和别名必须是非空单行文本列表")
    return list(dict.fromkeys(w.strip() for w in words))


def validate(cfg):
    cfg["keywords"] = unique(cfg["keywords"])
    if not cfg["keywords"]:
        raise ValueError("至少保留一个关键词")
    if type(cfg["min_likes"]) is not int or cfg["min_likes"] < 0:
        raise ValueError("点赞阈值应为非负整数")
    for profile in cfg["profiles"].values():
        for key in ("queries", "match"):
            profile[key] = unique(profile[key])
    return cfg


def load(path=CONFIG):
    return validate(json.loads(path.read_text(encoding="utf-8-sig")))


def save(path, data):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


@contextmanager
def lock(path):
    # 操作系统在进程退出时自动释放，异常中断后无需删除锁文件。
    with path.open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError(f"已有任务占用 {path.name}") from e
        yield


def update(action, words, path=CONFIG):
    with lock(path.with_suffix(".lock")):
        cfg = load(path)
        previous = cfg["keywords"]
        words = unique(words)
        if not words:
            raise ValueError("请提供关键词")
        if action == "add":
            words = unique(previous + words)
        elif action == "remove":
            missing = set(words) - set(previous)
            if missing:
                raise ValueError(f"未找到 {sorted(missing)}，配置未修改")
            words = [w for w in previous if w not in words]
        elif action != "set":
            raise ValueError(action)
        cfg["keywords"] = words
        save(path, validate(cfg))
        return load(path)["keywords"]


def number(v):
    if v is None:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(万|[wWkK])?\+?", str(v).strip().replace(",", ""))
    if not m:
        return None
    scale = {None: 1, "k": 1000, "w": 10000, "万": 10000}
    return round(float(m[1]) * scale[m[2].lower() if m[2] else None])


class Batch:
    def __init__(self, channel, cfg, end, smoke=False):
        self.channel, self.cfg, self.end = channel, cfg, end
        self.start = end - timedelta(days=7)
        self.smoke = smoke
        self.rows = {}
        self.errors = []
        self.details = {"候选": 0, "成功": 0, "失败": 0, "跳过": 0}
        self.stats = {k: {"搜索成功": 0, "返回": 0, "计划": len(queries(cfg, k, channel)) *
                       (2 if channel == "小红书" else 1)} for k in cfg["keywords"]}
        if smoke:
            for s in self.stats.values():
                s["计划"] = 1

    def plan(self, name):
        q = queries(self.cfg, name, self.channel)
        return q[:1] if self.smoke else q

    def record(self, name, count):
        self.stats[name]["搜索成功"] += 1
        self.stats[name]["返回"] += count

    def add(self, name, url, date, title, body, author, likes, *, official=False,
            review=False, comments=None, collects=None, reads=None, basis="正文"):
        if date and not self.start <= date < self.end:
            return
        if likes is not None and likes < self.cfg["min_likes"]:
            return
        label = relevance(self.cfg, name, title, body)
        if not label:
            return
        if review or not date:
            label = "待复核"
        elif official:
            label = "疑似官方"
        if url not in self.rows:
            hit = RISK.search(title + " " + body)
            self.rows[url] = dict(platform=self.channel, date=str(date or "未知"), title=title,
                                  author=author, likes=likes, reads=reads, comments=comments,
                                  collects=collects, url=url, matches={}, risk=hit[0] if hit else "",
                                  body=body, basis=basis if body else "仅标题",
                                  excerpt=" ".join(body.split())[:160])
        self.rows[url]["matches"][name] = label

    def subjects(self, origins, title, body):
        # 检索词只决定召回，明确提及的其他监控主体也应得到归属。
        for name in self.stats:
            if name in origins or relevance(self.cfg, name, title, body) in ("相关", "商业体/项目"):
                yield name

    def summary(self):
        planned = sum(x["计划"] for x in self.stats.values())
        ok = sum(x["搜索成功"] for x in self.stats.values())
        status = "失败" if not ok else "不完整" if self.errors or ok != planned else "完成"
        return dict(status=status, searches=ok, planned=planned, keywords=self.stats,
                    errors=self.errors, details=self.details, count=len(self.rows))
