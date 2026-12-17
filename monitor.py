"""双平台周报的命令行入口。"""
import argparse
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from weekly import report, wechat, xhs
from weekly.core import Batch, ROOT, load, lock, now, update, queries, weekly_end, save


def execute(batch, folder):
    def checkpoint(current):
        save(folder / f"{current.channel}.progress.json", dict(current.summary(),
             start=str(current.start), end_exclusive=str(current.end), items=list(current.rows.values())))

    try:
        (wechat if batch.channel == "微信" else xhs).run(batch, progress=checkpoint)
    except Exception as e:
        reason = str(e) if isinstance(e, (RuntimeError, xhs.VerificationRequired)) else type(e).__name__
        batch.errors.append(f"{batch.channel} 已停止，{reason}")
    summary = batch.summary()
    save(folder / f"{batch.channel}.json", dict(summary, start=str(batch.start),
         end_exclusive=str(batch.end), items=list(batch.rows.values())))
    print(batch.channel, summary["status"], len(batch.rows), "条", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("show", help="列出当前关键词和查询计划")
    for command in ("add", "remove", "set"):
        sub.add_parser(command).add_argument("words", nargs="+")
    for command in ("run", "smoke"):
        p = sub.add_parser(command)
        if command == "run":
            p.add_argument("--mail", action="store_true", help="周四批次经校验后投递到固定邮箱")
        dates = p.add_mutually_exclusive_group()
        dates.add_argument("--end", type=date.fromisoformat, help="结束日期，不含当天，默认北京时间今天")
        dates.add_argument("--weekly", action="store_true", help="以最近的周四零点为截止点")
        if command == "smoke":
            p.add_argument("--keyword", help="仅本次抽查，不写入配置")
    args = parser.parse_args()
    if getattr(args,"mail",False) and not args.weekly:
        parser.error("--mail 仅限 run --weekly")
    if args.action in ("add", "remove", "set"):
        print("已保存并回读", json.dumps(update(args.action, args.words), ensure_ascii=False))
        return 0
    cfg = load()
    channels = ["微信", "小红书"]
    if args.action == "show":
        print(f"两个平台共用 {len(cfg['keywords'])} 个主体，已知点赞数至少 {cfg['min_likes']}")
        for k in cfg["keywords"]:
            print(k, *(f"{ch} {len(queries(cfg, k, ch)) * (2 if ch == '小红书' else 1)} 次" for ch in channels))
        return 0
    smoke = args.action == "smoke"
    if smoke:
        cfg["keywords"] = [args.keyword or cfg["keywords"][0]]
    with lock(ROOT / "weekly.lock"):
        started = now()
        end = weekly_end(started.date()) if args.weekly else args.end or started.date()
        batches = [Batch(ch, cfg, end, smoke) for ch in channels]
        folder = ROOT / "reports" / args.action / f"{end}_{started:%Y%m%d_%H%M%S_%f}"
        folder.mkdir(parents=True, exist_ok=False)
        save(folder / "config.json", cfg)
        print(f"报告目录 {folder}", flush=True)
        logging.getLogger().setLevel(logging.WARNING)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(execute, batch, folder) for batch in batches]
            for job in jobs:
                job.result()
        summary = report.write(batches, folder, "在线抽查" if smoke else "周报")
        print(summary["status"], folder / "report.md")
        if not smoke:
            from weekly.delivery import export
            try:
                with lock(folder / "export.lock"):
                    book, meta = export(folder)
            except Exception as exc:
                print(f"Excel 导出失败，原始报告已保留。{type(exc).__name__}", file=sys.stderr)
                return 4
        for source in summary["sources"].values():
            for error in source["errors"]:
                print(error)
        ai=summary.get("semantic")
        if ai and ai["success"] != ai["total"]:
            print("语义分析有缺口",ai)
            return 5
        if not smoke and args.mail:
            from weekly.delivery import prepare, send
            send(book,meta,prepare(book,meta,weekly=True),weekly=True)
        return {"完成": 0, "不完整": 2, "失败": 3}[summary["status"]]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RuntimeError) as e:
        sys.exit(f"运行失败 {e}")
