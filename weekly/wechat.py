import re
from importlib import import_module
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from .core import now, CST
from .rules import official_account


def pubday(article, today):
    if article.get("publish_ts"):
        try:
            return datetime.fromtimestamp(int(article["publish_ts"]), CST).date()
        except (TypeError, ValueError, OSError, OverflowError):
            pass
    for raw in (article.get("publish_time"), article.get("time_str")):
        if not raw:
            continue
        s = raw.strip()
        m = re.match(r"(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})", s)
        if m:
            try:
                return datetime(*map(int, m.groups())).date()
            except ValueError:
                continue
        if s in ("今天", "刚刚", "昨天"):
            return today.date() - timedelta(days=int(s == "昨天"))
        m = re.fullmatch(r"(\d{1,4})\s*(小时|分钟|天|周|月|年)前", s)
        if m:
            minutes = {"分钟": 1, "小时": 60, "天": 1440, "周": 10080, "月": 43200, "年": 525600}
            try:
                return (today - timedelta(minutes=int(m[1]) * minutes[m[2]])).date()
            except OverflowError:
                continue
        m = re.fullmatch(r"(\d{1,2})月(\d{1,2})日", s)
        if m:
            for year in (today.year, today.year - 1):
                try:
                    day = datetime(year, int(m[1]), int(m[2])).date()
                except ValueError:
                    continue
                if day <= today.date():
                    return day
    return None


def key(article):
    u = urlsplit(article["url"])
    if u.hostname != "mp.weixin.qq.com" or u.scheme != "https":
        return None
    params = parse_qs(u.query)
    if "__biz" in params and "mid" in params:
        return tuple(params.get(k, [""])[0] for k in ("__biz", "mid", "idx"))
    return article["url"]


def ingest(batch, article, names, today):
    date = pubday(article, today)
    if article.get("status") in ("deleted", "violation"):
        return
    body = article.get("content_text") or article.get("snippet") or article.get("desc") or ""
    title = article.get("title_wx") or article.get("title") or ""
    account = article.get("account") or ""
    for name in batch.subjects(names, title, body):
        official = official_account(name, article)
        batch.add(name, article["url"], date, title, body, account, article.get("like_num"),
                  reads=article.get("read_num"), official=official,
                  review=article.get("status") != "ok",
                  basis="正文" if article.get("content_text") else "搜索摘要")


def run(batch, query_map=None, progress=None):
    collectors = "weixin-dev.wechat_monitor.collectors"
    reader = import_module(collectors + ".wx_article").WechatArticleReader()
    search_type = import_module(collectors + ".wx_search").YuanbaoCollector
    cache = {}
    for name in (batch.stats if query_map is None else query_map):
        today = now()
        print(f"[微信] {name} 开始检索", flush=True)
        search = search_type()
        queries = batch.plan(name) if query_map is None else query_map[name]
        try:
            items = search.search_many(queries, scrolls=0 if batch.smoke else 3, gap=(4, 6), retries=1)
        except Exception as exc:
            batch.errors.append(f"{name} 搜索中断 {type(exc).__name__}")
            if getattr(search, "blocked", False):
                break
            continue
        for q in queries:
            if q in search.query_counts:
                batch.record(name, search.query_counts[q])
            else:
                batch.errors.append(f"{q} 未能确认搜索结果")
        targets = {}
        for a in items:
            k = key(a)
            if not k:
                continue
            d = pubday(a, today)
            if d and (d < batch.start - timedelta(days=1) or d > batch.end):
                continue
            targets[k] = cache.get(k, a)
        fresh = [a for k, a in targets.items() if k not in cache and a.get("permanent")]
        if batch.smoke:
            fresh = fresh[:2]
            targets = {key(a): a for a in fresh}
        if fresh:
            print(f"[微信] {name} 核验 {len(fresh)} 篇文章", flush=True)
            batch.details["候选"] += len(fresh)
            try:
                reader.enrich(fresh)
            except Exception as exc:
                batch.errors.append(f"{name} 直读中断 {type(exc).__name__}")
            failed = sum(a.get("status") != "ok" for a in fresh)
            batch.details["失败"] += failed
            batch.details["成功"] += len(fresh) - failed
            if failed:
                batch.errors.append(f"{name} 有 {failed} 篇未能读取全文")
        cache.update(targets)
        for article in targets.values():
            if key(article):
                try:
                    ingest(batch, article, [name], today)
                except (ValueError, TypeError, AttributeError) as exc:
                    batch.errors.append(f"{name} 文章字段异常 {type(exc).__name__}")
        if search.blocked:
            raise RuntimeError("微信搜索要求验证，已停止本渠道")
        if progress:
            progress(batch)
