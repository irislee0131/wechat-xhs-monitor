"""将本次双平台周报转换为可筛选的工作簿，并通过腾讯 Agently Mail 投递。"""
import argparse
import base64
import hashlib
import json
import subprocess
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree

from .core import ROOT, lock, now, save

RECIPIENT = "irislee0131@foxmail.com"
OUTPUTS = ROOT / "outputs" / "01a27e0d-a091-7911-aff3-c4318b2308f4"
RUNTIME = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node"
BUILDER = ROOT / "weekly/excel/build.mjs"


def mail_client():
    root = ROOT / ".tools/mail/node_modules/.pnpm"
    paths = list(root.glob("@tencent-qqmail+agently-cli-win32-x64@1.0.19/node_modules/@tencent-qqmail/agently-cli-win32-x64/bin/agently-cli.exe"))
    if len(paths) != 1:
        raise RuntimeError("未找到项目使用的腾讯 Agently Mail 客户端")
    return paths[0]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def period(meta):
    end = date.fromisoformat(meta["end_exclusive"])
    start = date.fromisoformat(meta["start"])
    if end - start != timedelta(days=7):
        raise ValueError("统计区间异常")
    return f"{start}至{end-timedelta(days=1)}"


def complete(meta):
    ai = meta.get("semantic")
    if ai and ai["total"] != ai["success"]:
        return False
    if meta["mode"] != "周报" or meta["status"] != "完成" or set(meta["sources"]) != {"微信", "小红书"}:
        return False
    for src in meta["sources"].values():
        if src["status"] != "完成" or src["errors"] or not src["planned"] or src["searches"] != src["planned"]:
            return False
        if any(k["搜索成功"] != k["计划"] for k in src["keywords"].values()):
            return False
        d = src["details"]
        if d["失败"] or d["跳过"] or d["成功"] != d["候选"]:
            return False
    return True


def verify_workbook(book, meta):
    with zipfile.ZipFile(book) as z:
        if z.testzip() or any(f.endswith("vbaProject.bin") for f in z.namelist()):
            raise ValueError("工作簿损坏或包含宏")
        sheet = ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml"))
        if "semantic" in meta:
            ai=meta["semantic"]
            end=7+len(meta["sources"]["微信"]["keywords"])
            def value(col):
                return int(float(sheet.find(f".//{{*}}c[@r='{col}{end}']/{{*}}v").text))
            if value("B")!=ai["total"] or sum(map(value,"JKL"))!=ai["focus"] or value("O")!=ai["total"]-ai["success"]:
                raise ValueError("语义统计不符")
            if sheet.find(".//{*}c[@t='e']") is not None:
                raise ValueError("语义总览计算异常")
            ev=meta.get("events")
            sizes=(ev["focus"],len(ev["groups"]),ai["total"]) if ev else (ai["focus"],ai["total"])
            for index,n in enumerate(sizes,1):
                merged=ev and index<3
                col="P" if merged else "Z"
                detail=ElementTree.fromstring(z.read(f"xl/worksheets/sheet{index+1}.xml"))
                table=ElementTree.fromstring(z.read(f"xl/tables/table{index}.xml"))
                if table.find("{*}autoFilter").get("ref")!=f"A4:{col}{max(5,n+4)}":
                    raise ValueError("语义表筛选范围异常")
                formulas={c.get("r"):c.find("{*}f").text for c in detail.findall(".//{*}c") if c.find("{*}f") is not None}
                expected={f"G{i}":f'HYPERLINK(Z{i},"查看原文")' for i in range(5,n+5)}
                if merged:
                    expected={}
                    cursor=5
                    for g in ev["groups"]:
                        if index==2 or g["level"] in ("L2","L3","L4"):
                            expected[f"G{len(expected)+5}"]=f"""HYPERLINK("#'原文索引'!A{cursor}","查看来源")"""
                        cursor+=len(g["ids"])
                    if cursor!=ai["total"]+5:
                        raise ValueError("原文索引篇数异常")
                if formulas!=expected or detail.find(".//{*}c[@t='e']") is not None:
                    raise ValueError("语义明细公式异常")
            return
        table = ElementTree.fromstring(z.read("xl/tables/table1.xml"))
        if table.find("{*}autoFilter").get("ref") != f"A7:O{max(8, 7+meta['total'])}":
            raise ValueError("筛选范围与结果行数不符")
        expected = {"B3":meta["sources"]["微信"]["count"],"B4":meta["sources"]["小红书"]["count"],
                    "B5":meta["total"],"F3":meta["counts"].get("待复核",0),
                    "F4":meta["counts"].get("疑似官方",0)}
        for key, count in expected.items():
            if float(sheet.find(f".//{{*}}c[@r='{key}']/{{*}}v").text) != count:
                raise ValueError(f"{key} 与报告不符")
        if sheet.find(".//{*}c[@t='e']") is not None:
            raise ValueError("表格存在计算错误")
        for c in sheet.findall(".//{*}c"):
            formula = c.find("{*}f")
            pos = c.get("r")
            if formula is not None and pos not in (*expected, "F5"):
                if pos[0] != "H" or formula.text != f'HYPERLINK(O{pos[1:]},"查看原文")':
                    raise ValueError("非预期公式")


def export(folder):
    meta = read(folder / "status.json")
    cfg = read(folder / "config.json")
    if any(list(src["keywords"]) != cfg["keywords"] for src in meta["sources"].values()):
        raise ValueError("采集名单与本次配置不符")
    prefix = "双平台舆情周报" if complete(meta) else "双平台舆情记录_待复核"
    if meta.get("events"):
        prefix += "_合并版"
    dest = OUTPUTS / folder.name / f"{prefix}_{period(meta)}.xlsx"
    scratch = folder / "workbook.xlsx"
    node = RUNTIME / "bin/node.exe"
    subprocess.run([node, BUILDER, folder, scratch], check=True, cwd=ROOT, timeout=240)
    verify_workbook(scratch, meta)
    dest.parent.mkdir(parents=True, exist_ok=True)
    scratch.replace(dest)
    save(folder / "workbook.json", {"path":str(dest), "sha256":hashlib.sha256(dest.read_bytes()).hexdigest()})
    print("Excel", dest)
    return dest, meta


def cli(cwd, args):
    result = subprocess.run([mail_client(), *args], cwd=cwd, capture_output=True, timeout=120)
    try:
        response = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise RuntimeError(f"邮件客户端未返回可核实的结果，退出码 {result.returncode}") from None
    if result.returncode or response.get("ok") is False:
        raise RuntimeError(f"Agently Mail 调用未成功，退出码 {result.returncode}")
    return response


def prepare(book, meta, *, trial=False, weekly=False):
    subject = "微信公众号与小红书舆情周报（" + period(meta) + "）"
    src = meta["sources"]
    body = (f"你好，\n\n附件是{period(meta)}的双平台舆情汇总表，共监控 {len(src['微信']['keywords'])} 个主体。"
            f"按平台去重后共有 {meta['total']} 条，其中微信 {src['微信']['count']} 条，"
            f"小红书 {src['小红书']['count']} 条。\n\n"
            f"其中 {meta['counts'].get('待复核',0)} 条待复核，{meta['counts'].get('疑似官方',0)} 条来自疑似官方账号。"
            "表内可按主体、平台及归类筛选，点击“查看原文”核对具体内容。"
            "语义等级和原文引句供复核，规则命中仅作参考。互动数据空白表示未获取。")
    if trial:
        subject = "【测试·待复核】" + subject
        body += "\n\n本次测试微信检索完成 46/46，小红书完成 50/68。广州科学城集团和知识城集团检索有缺口，含 12 条存档补录。"
    elif weekly and not complete(meta):
        subject = "【采集不完整·待复核】" + subject
        coverage = "，".join(f"{name}检索 {s['searches']}/{s['planned']}，详情成功 {s['details']['成功']}/{s['details']['候选']}" for name,s in src.items())
        body = "本期存在采集缺口，不能据此认定没有相关舆情。"+coverage+"。\n\n"+body
    if meta.get("semantic"):
        ai = meta["semantic"]
        body += (f"\n\n按文章和主体分别判断，语义分析完成 {ai['success']}/{ai['total']} 条，"
                 f"其中 L2 及以上 {ai['focus']} 条。多篇报道可能涉及同一事件，建议先阅读重点风险清单并核对原文。")
    if meta.get("events"):
        ev=meta["events"]
        body+=f"\n\n同一主体的重复报道合并后共 {len(ev['groups'])} 条明细，其中 {ev['focus']} 项达到 L2 及以上。请在原文索引中按编号查阅全部来源。"
        if ev['failed']:
            body+=f"有 {ev['failed']} 批归并未完成，相关记录逐篇保留。"
    args = ["message", "+send", "--to", RECIPIENT, "--subject", subject,
            "--body", body, "--attachment", "./"+book.name]
    payload = cli(book.parent, [*args, "--dry-run"])["calls"]
    if len(payload) != 1:
        raise ValueError("邮件预览调用数量异常")
    request = payload[0]["body"]
    if request["to"] != [{"email":RECIPIENT}] or request.get("cc") or request.get("bcc"):
        raise ValueError("收件人不匹配")
    attachment, = request["attachments"]
    if attachment["filename"] != book.name or base64.b64decode(attachment["content"]) != book.read_bytes():
        raise ValueError("附件预检失败")
    print("收件人及单个 Excel 附件已通过本地预检，尚未发送")
    return args


def send(book, meta, args, *, trial=False, weekly=False):
    if trial:
        if (hashlib.sha256(book.read_bytes()).hexdigest() != "51d2e75a4302e47e5b2a4f17edb6d1c5bd15cef85c9fa26d0ec22c948432c5c7"
            or period(meta)!="2026-12-09至2026-12-15" or meta["total"]!=142):
            raise ValueError("只允许测试本次已核对的语义版工作簿")
    elif weekly:
        ai=meta.get("semantic",{})
        if (meta["mode"]!="周报" or meta["status"] not in ("完成","不完整")
            or not ai or ai["success"]!=ai["total"] or ai["success"]<meta["total"]
            or set(meta["sources"])!={"微信","小红书"}
            or date.fromisoformat(meta["end_exclusive"]).weekday()!=3
            or (not complete(meta) and (not meta["total"] or "【采集不完整·待复核】" not in args[args.index("--subject")+1]))):
            raise ValueError("未通过周报投递校验，未发送")
    elif not complete(meta):
        raise ValueError("抽查或不完整周报不自动投递")
    ledger = ROOT / "reports/delivery"
    ledger.mkdir(parents=True, exist_ok=True)
    receipt = ledger / (period(meta)+("-test.json" if trial else ".json"))
    with lock(ledger / "send.lock"):
        if receipt.exists():
            raise RuntimeError("本期已投递或状态待核实，请查看发送记录，禁止重复发送")
        if not cli(book.parent, ["auth","status"])["data"].get("logged_in"):
            raise RuntimeError("Agently Mail 需要微信授权，未发送")
        event = dict(recipient=RECIPIENT, time=now().isoformat(), status="待核实",
                     workbook=book.name, sha256=hashlib.sha256(book.read_bytes()).hexdigest())
        save(receipt, event)
        result = cli(book.parent, [*args, "--confirmed"])
        if result.get("data", result).get("queued") is not True:
            raise RuntimeError("未取得排队回执，请先核对发件记录")
        event["status"] = "已进入发送队列"
        save(receipt, event)
        print(event["status"], receipt)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--action", choices=["excel","preview","send","test-send"], default="excel")
    options = parser.parse_args()
    folder = options.folder.resolve(strict=True)
    if folder.parent != ROOT / "reports/run":
        raise ValueError("请指定本项目 reports/run 下的本次报告目录")
    with lock(folder / "export.lock"):
        trial=options.action=="test-send"
        if trial or (options.action == "send" and (folder / "workbook.json").exists()):
            meta = read(folder / "status.json")
            record = read(folder / "workbook.json")
            book = Path(record["path"]).resolve(strict=True)
            if book.parent != OUTPUTS / folder.name or book.suffix != ".xlsx":
                raise ValueError("附件位置不匹配")
            if hashlib.sha256(book.read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError("附件已发生变化，请重新生成并核对")
            verify_workbook(book, meta)
        else:
            book, meta = export(folder)
        if options.action in ("preview","send","test-send"):
            args = prepare(book, meta, trial=trial)
            if options.action != "preview":
                send(book, meta, args, trial=trial)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
