"""网络中断后分平台补采，使用本轮快照和同一日期。保留首轮证据。"""
import argparse
from datetime import date
from pathlib import Path
from . import xhs, wechat, report
from .core import ROOT, Batch, load, lock, save, now
from .delivery import read


def snapshot(batch):
    return dict(batch.summary(), start=str(batch.start), end_exclusive=str(batch.end),
                items=list(batch.rows.values()))


def restore(channel, cfg, data):
    batch = Batch(channel, cfg, date.fromisoformat(data["end_exclusive"]))
    if list(batch.stats) != list(data["keywords"]) or str(batch.start) != data["start"]:
        raise ValueError("补采名单或周期不匹配")
    batch.stats = data["keywords"]
    batch.details = data["details"]
    batch.rows = {i["url"]:i for i in data["items"]}
    batch.errors = data["errors"]
    return batch


def recover_notes(batch, output):
    # 首轮未能核验的候选需要新的搜索上下文。按主体随搜随验，令牌只留在内存。
    xhs.run(batch, progress=lambda b: save(output, snapshot(b)))


def latest_notes(folder):
    path=folder/"recheck/小红书.json"
    if not path.exists(): path=folder/"小红书.json"
    data=read(path)
    for saved in [folder/"小红书.progress.json",folder/"recheck/小红书.progress.json"]:
        if saved.exists() and saved.stat().st_mtime_ns>path.stat().st_mtime_ns:
            newer=read(saved)
            if newer["end_exclusive"]==data["end_exclusive"] and newer["searches"]>=data["searches"]:
                data=newer
                path=saved
    return data


def resume_notes(batch, output):
    # 仅在已查明该主体的成功查询为计划中的连续前缀时，可从断点继续。
    if batch.details["候选"] != batch.details["成功"]:
        raise ValueError("缺少详情，无法仅补查询")
    skip = set()
    pending = []
    for name, s in batch.stats.items():
        if s["搜索成功"] == s["计划"]:
            continue
        pairs = [(name, q, sort) for q in batch.plan(name) for sort in ("最新", "综合")]
        done = pairs[:s["搜索成功"]]
        if "已完成查询" in s and s["已完成查询"]!=[[q,o] for _,q,o in done]:
            raise ValueError("查询顺序与快照不匹配")
        s["已完成查询"]=[[q,o] for _,q,o in done]
        if any(e.startswith(f"{q}（{sort}）搜索失败") for _,q,sort in done for e in batch.errors):
            raise ValueError("查询记录存在中段缺口，不能按连续前缀补采")
        skip.update(done)
        pending.append(name)
    if not pending:
        raise ValueError("无待补查询")
    with xhs.service():
        client = xhs.Client()
        batch.errors = []
        for name in set(batch.stats)-set(pending):
            skip.update((name,q,o) for q in batch.plan(name) for o in ('最新','综合'))
        xhs.collect(batch,client,progress=lambda b:save(output,snapshot(b)),skip=skip)


def recover_articles(batch, original, output):
    # 无需重采已有完整结果的检索词。历史明细没有失败原文清单时重采受影响主体。
    if any("要求验证" in e for e in original["errors"]):
        raise RuntimeError("平台要求验证，请先检查登录及访问状态")
    previous = restore("微信", batch.cfg, original)
    plans = {}
    for name, stats in previous.stats.items():
        missing = stats["计划"] - stats["搜索成功"]
        retry = [q for q in batch.plan(name) if f"{q} 未能确认搜索结果" in previous.errors]
        bad_details = any(e.startswith(name+" ") and "未能确认搜索结果" not in e
                          for e in previous.errors)
        if bad_details or len(retry) != missing:
            plans[name] = batch.plan(name)
        else:
            batch.stats[name] = stats.copy()
            if retry:
                plans[name] = retry
    # 其他无法归因的故障不作成功处理。
    if not plans or any(e.startswith("微信 已停止") for e in previous.errors):
        raise RuntimeError("存在未定位的微信错误，请检查首轮记录")
    batch.rows = previous.rows.copy()
    batch.details["候选"] = batch.details["成功"] = previous.details["成功"]
    print("需要补采的查询", plans, flush=True)
    wechat.run(batch, query_map=plans, progress=lambda b: save(output, snapshot(b)))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    p.add_argument("channel",choices=["微信","小红书","汇总","小红书续采"])
    args=p.parse_args()
    folder=args.folder.resolve(strict=True)
    if folder.parent!= ROOT/"reports/run":
        raise ValueError("请选择本项目的周报目录")
    cfg=load(folder/"config.json")
    out=folder/"recheck"
    out.mkdir(exist_ok=True)
    channels=("微信","小红书")
    if args.channel=="汇总":
        with lock(ROOT/"weekly.lock"),lock(out/"微信.lock"),lock(out/"小红书.lock"):
            first=read(folder/"status.json")
            target=ROOT/"reports/run"/(folder.name+"_补采_"+now().strftime("%H%M%S"))
            target.mkdir()
            batches=[]
            for ch in channels:
                path=out/(ch+".json")
                data=read(path if path.exists() else folder/path.name)
                if data["end_exclusive"]!=first["end_exclusive"]:
                    raise ValueError("周期不匹配")
                batch=restore(ch,cfg,data)
                batches.append(batch)
                save(target/path.name,snapshot(batch))
            save(target/"config.json",cfg)
            result=report.write(batches,target,"周报")
            print(result["status"],target)
        return
    ch=args.channel
    if ch=="小红书续采":
        with lock(out/"小红书.lock"):
            data=latest_notes(folder)
            saved=out/"小红书.progress.json"
            batch=restore("小红书",cfg,data)
            try:
                resume_notes(batch,saved)
            except xhs.VerificationRequired as exc:
                print(str(exc),flush=True)
                raise SystemExit(2)
            save(out/"小红书.json",snapshot(batch))
            result=batch.summary()
            print(result["status"],result["searches"],result["details"],result["errors"])
            if result['status']!='完成': raise SystemExit(2)
        return
    original=read(folder/(ch+".json"))
    if original["status"]=="完成":
        raise ValueError("此平台已完成")
    batch=Batch(ch,cfg,date.fromisoformat(original["end_exclusive"]))
    with lock(out/(ch+".lock")):
        try:
            if ch=="小红书":
                recover_notes(batch,out/(ch+".progress.json"))
            else:
                recover_articles(batch,original,out/(ch+".progress.json"))
        except Exception as exc:
            batch.errors.append(str(exc) if type(exc) is RuntimeError else type(exc).__name__)
        result=snapshot(batch)
        save(out/(ch+".json"),result)
        print(result["status"],result["searches"],result["details"],result["errors"])


if __name__=="__main__":
    main()
