import csv
import html
import re
from collections import Counter
from pathlib import Path
from urllib.parse import quote

from .core import now, save
from .semantic import analyze, LEVELS


def assessment(row):
    return " / ".join(f"{name} {a['level']} {a.get('tone','')} {a.get('tags','')} {a.get('summary','')}"
                      for name,a in row.get("ai",{}).items())


def cell(v):
    if v is None:
        return "—"
    return re.sub(r"([\\|*\x60_\[\]])", r"\\\1", html.escape(" ".join(str(v).split())))


def safe_csv(v):
    if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + v
    return v


def group(row):
    labels = row["matches"].values()
    for label in ("相关", "商业体/项目", "疑似官方", "待复核"):
        if label in labels:
            return label


def tags(row):
    return " / ".join(f"{k}（{v}）" for k, v in row["matches"].items())


def write(batches, folder: Path, mode, *, previous=None):
    folder.mkdir(parents=True, exist_ok=True)
    b = batches[0]
    sources = {x.channel: x.summary() for x in batches}
    rows = sorted((r for x in batches for r in x.rows.values()),
                  key=lambda r: (bool(r["risk"]), r["date"], r["likes"] or 0), reverse=True)
    ai = analyze(rows,folder) if mode=="周报" else None
    if ai:
        rows.sort(key=lambda r:max((LEVELS.index(a["level"]) if a["level"] in LEVELS else -1
                                    for a in r["ai"].values()),default=-1),reverse=True)
    ok = all(x["status"] == "完成" for x in sources.values())
    status = "完成" if ok else "不完整" if any(x["searches"] for x in sources.values()) else "失败"
    counts = Counter(group(r) for r in rows)
    summary = dict(mode=mode, status=status, start=str(b.start), end_exclusive=str(b.end),
                   generated=now().isoformat(), sources=sources, counts=dict(counts),
                   total=len(rows), min_likes=b.cfg["min_likes"])
    if ai:
        summary["semantic"]=ai
        from .events import consolidate
        summary["events"]=consolidate(rows,folder,previous)
        summary["archive_only"]=sum(r.get("archive_only",False) for r in rows)
    save(folder / "report.json", dict(summary, items=[{k:v for k,v in r.items() if k!="body"} for r in rows]))
    with (folder / "report.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow("平台 日期 主体和相关性 标题 来源 点赞 阅读 评论 收藏 规则命中 摘要 链接 语义研判".split())
        for r in rows:
            w.writerow(map(safe_csv, [r["platform"], r["date"], tags(r), r["title"], r["author"],
                                      r["likes"], r["reads"], r["comments"], r["collects"], r["risk"],
                                      r["excerpt"], r["url"],assessment(r)]))
    lines = [f"# 微信公众号与小红书舆情周报 · {mode}", "",
             f"北京时间 {b.start} 起至 {b.end} 零点前，采集状态 **{status}**。", "",
             f"相关 {counts['相关']} 条，商业体/项目 {counts['商业体/项目']} 条，"
             f"疑似官方 {counts['疑似官方']} 条，待复核 {counts['待复核']} 条。", "",
             f"已知点赞数低于 {b.cfg['min_likes']} 的记录已排除。— 表示数据不可得。"
             "风险词只提示复核，不代表事实认定。结果受平台收录和搜索排序限制。", ""]
    if ai:
        lines += [f"## 语义研判 · {ai['model']}", "",
                  f"按文章与主体分别分析，成功 {ai['success']}/{ai['total']}，L2 及以上 {ai['focus']} 条。未分析或待核实均不能视作无风险。", ""]
        ev=summary["events"]
        records=[r for r in rows for _ in r["ai"]]
        lines.append(f"归并后重点事项 {ev['focus']} 条，按组内最高等级提示。归并失败的 {ev['failed']} 个批次逐篇保留。")
        for g in ev["groups"]:
            if g["level"] in LEVELS[2:]:
                link=quote(records[g["ids"][0]]["url"],safe=':/?&=%+-_.')
                lines.append(f"- {g['code']} · {cell(g['name'])} · {g['level']} · {len(g['ids'])} 篇 · {cell(g['summary'])} {cell(g['extra'])} [代表原文]({link})")
        lines.append("")
    if mode != "周报":
        lines += ["**仅用于验证流程，不能据此判断整周舆情。**", ""]
    if not ok:
        lines += ["**采集有缺口，未检出不代表没有相关内容。**", ""]
    for channel, s in sources.items():
        d = s["details"]
        lines += [f"- {channel} {s['status']}，查询 {s['searches']}/{s['planned']}，"
                  f"详情成功 {d['成功']}/{d['候选']}，失败 {d['失败']}，跳过 {d['跳过']}，"
                  f"去重后 {s['count']} 条。"]
        lines += ["  - " + cell(e) for e in s["errors"]]
    lines += ["", "## 按主体查看", "", "同一内容可匹配多个主体。下表按主体计数，含疑似官方及待复核。", "",
              "| 主体 | 微信命中 | 微信查询 | 小红书命中 | 小红书查询 |", "|---|---:|---:|---:|---:|"]
    for name in b.cfg["keywords"]:
        parts = [cell(name)]
        for x in batches:
            s = x.stats[name]
            found = sum(name in r["matches"] for r in x.rows.values())
            parts += [str(found) if found or s["搜索成功"] else "—",
                      f"{s['搜索成功']}/{s['计划']}"]
        lines.append("| " + " | ".join(parts) + " |")
    for label in ("相关", "商业体/项目", "疑似官方", "待复核"):
        if not counts[label]:
            continue
        lines += ["", f"## {label}（{counts[label]}）", "",
                  "| 日期 | 平台 | 主体 | 来源 | 标题与原文 | 赞 | 语义研判 | 规则命中 |", "|---|---|---|---|---|---:|---|---|"]
        for r in rows:
            if group(r) != label:
                continue
            link = quote(r["url"], safe=":/?&=%+-_.")
            text = cell(r["title"] or r["excerpt"][:36] or "查看原文")
            lines.append(f"| {r['date']} | {r['platform']} | {cell(tags(r))} | {cell(r['author'])} | "
                         f"[{text}]({link}) | {cell(r['likes'])} | {cell(assessment(r))} | {cell(r['risk'])} |")
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    save(folder / "status.json", summary)
    return summary
