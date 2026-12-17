"""本机 Streamable HTTP MCP 客户端，仅调用登录检查、搜索和详情。"""
import http.client
import json
import os
import re
import socket
import subprocess
import time
import random
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timedelta

from .core import ROOT, CST, number

FOLDER = ROOT / "xiaohongshu-mcp"
HOST, PORT = "127.0.0.1", 18060


class VerificationRequired(RuntimeError):
    pass


class Pacer:
    """限速从上个请求完成后开始，搜索和详情共用一个串行队列。"""
    def __init__(self):
        self.searches=0
        self.calls=0

    def wait(self,method):
        if method not in ('search_feeds','get_feed_detail'):
            return
        search=method=='search_feeds'
        if self.calls:
            delay=random.uniform(9,15) if search else random.uniform(3,6)
            if search and self.searches and self.searches%6==0:
                delay+=random.uniform(35,55)
                print('[小红书] 批次间暂停约',round(delay),'秒',flush=True)
            time.sleep(delay)
        self.calls+=1
        self.searches+=int(search)


def listening():
    try:
        with socket.create_connection((HOST, PORT), timeout=1):
            return True
    except OSError:
        return False


@contextmanager
def service():
    if listening():
        yield
        return
    if not (FOLDER / "cookies.json").exists():
        raise RuntimeError("缺少登录文件，请在小红书目录运行 login.cmd")
    tmp = FOLDER / "tmp"
    tmp.mkdir(exist_ok=True)
    env = dict(os.environ, LOCALAPPDATA=str(FOLDER / "appdata"), TEMP=str(tmp),
               TMP=str(tmp), XHS_PROXY="direct://")
    proc = subprocess.Popen([str(FOLDER / "xiaohongshu-mcp.exe"), "-port", f"{HOST}:{PORT}"],
                            cwd=FOLDER, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            if proc.poll() is not None:
                raise RuntimeError("小红书 MCP 启动失败")
            if listening():
                yield
                return
            time.sleep(.5)
        raise RuntimeError("小红书 MCP 启动超时")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(10)


def parse_response(raw, request_id):
    if raw.lstrip().startswith("{"):
        msg = json.loads(raw)
        if msg.get("id") == request_id:
            return msg
    for event in raw.replace("\r\n", "\n").split("\n\n"):
        payload = "\n".join(line[5:].strip() for line in event.splitlines() if line.startswith("data:"))
        if payload and payload != "[DONE]":
            msg = json.loads(payload)
            if msg.get("id") == request_id:
                return msg
    raise RuntimeError("MCP 响应无对应请求")


class Client:
    def __init__(self):
        self.pacer=Pacer()
        self.sid = None
        self.seq = 0
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "weekly", "version": "1.0"}})
        if init.get("serverInfo", {}).get("name") != "xiaohongshu-mcp":
            raise RuntimeError("18060 端口服务不匹配")
        self.rpc("notifications/initialized", {}, notify=True)
        for attempt in range(2):
            try:
                status = self.call("check_login_status", {})
            except VerificationRequired:
                raise
            except (RuntimeError, OSError, http.client.HTTPException, ValueError) as exc:
                if attempt:
                    raise RuntimeError("两次登录检查调用失败，请检查本机 MCP 和网络") from exc
                time.sleep(3)
                continue
            if "已登录" in status:
                break
            if "未登录" in status or "请先登录" in status:
                raise RuntimeError("小红书未登录，请在服务所在目录重新扫码")
            raise RuntimeError("小红书登录状态无法确认，请检查本机 MCP")

    def rpc(self, method, params, notify=False):
        self.seq += 1
        data = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            data["id"] = self.seq
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.sid:
            headers["Mcp-Session-Id"] = self.sid
        conn = http.client.HTTPConnection(HOST, PORT, timeout=150)
        try:
            conn.request("POST", "/mcp", json.dumps(data).encode(), headers)
            res = conn.getresponse()
            if not 200 <= res.status < 300:
                raise RuntimeError(f"MCP HTTP {res.status}")
            self.sid = res.getheader("Mcp-Session-Id") or self.sid
            raw = res.read().decode("utf-8")
        finally:
            conn.close()
        if notify:
            return
        result = parse_response(raw, self.seq).get("result")
        if result and result.get("isError") and any(
                "安全验证" in str(block.get("text", "")) or "身份验证" in str(block.get("text", ""))
                for block in result.get("content", [])):
            raise VerificationRequired("小红书要求本人扫码验证，停止本次采集")
        if not result or result.get("isError"):
            raise RuntimeError("MCP 调用失败")
        return result

    def call(self, name, args):
        self.pacer.wait(name)
        result = self.rpc("tools/call", {"name": name, "arguments": args})
        return "\n".join(b["text"] for b in result["content"] if b["type"] == "text")


def pubday(v):
    if not v:
        return None
    ts = int(v)
    return datetime.fromtimestamp(ts / 1000 if ts > 10**11 else ts, CST).date()


def search_one(batch, client, name, q, sort):
    notes = {}
    try:
        raw = client.call("search_feeds", {"keyword": q, "filters": {
            "sort_by": sort, "publish_time": "半年内"}})
        feeds = json.loads(raw)["feeds"]
        if not isinstance(feeds, list):
            raise ValueError("搜索结果格式错误")
        parsed_cards = 0
        for f in feeds:
            if not isinstance(f, dict):
                continue
            nid, card = str(f.get("id", "")), f.get("noteCard")
            if not isinstance(card, dict) or not card or not re.fullmatch("[a-fA-F0-9]{24}", nid):
                continue
            parsed_cards += 1
            approx = pubday(int(nid[:8], 16))
            if approx and approx < batch.start - timedelta(days=2):
                continue
            likes = number((card.get("interactInfo") or {}).get("likedCount"))
            if likes is not None and likes < batch.cfg["min_likes"]:
                continue
            previous, names = notes.setdefault(nid, (f, set()))
            names.add(name)
            if f.get("xsecToken") and not previous.get("xsecToken"):
                notes[nid] = (f, names)
        if feeds and not parsed_cards:
            raise ValueError("没有可识别的笔记卡片")
        batch.record(name, len(feeds))
    except VerificationRequired:
        raise
    except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, OSError,
            http.client.HTTPException, OverflowError) as exc:
        batch.errors.append(f"{q}（{sort}）搜索失败 {type(exc).__name__}")
        return {}
    return notes


def ingest(batch, nid, card, names, detail, date):
    metrics = {**(card.get("interactInfo") or {})}
    metrics.update({k: v for k, v in (detail.get("interactInfo") or {}).items()
                    if number(v) is not None})
    user = card.get("user") or {}
    title = detail.get("title") or card.get("displayTitle") or ""
    body = detail.get("desc") or ""
    for name in batch.subjects(names, title, body):
        batch.add(name, "https://www.xiaohongshu.com/explore/" + nid, date, title, body,
                  user.get("nickname") or user.get("nickName") or "", number(metrics.get("likedCount")),
                  comments=number(metrics.get("commentCount")), collects=number(metrics.get("collectedCount")))


def verify(batch, client, notes):
    candidates = list(notes.items())
    if batch.smoke:
        candidates = candidates[:2]
    batch.details["候选"] += len(candidates)
    failures = 0
    for i, (nid, (feed, names)) in enumerate(candidates):
        detail, date = {}, None
        if failures >= 3:
            batch.details["跳过"] += 1
        else:
            if i % 10 == 0:
                print(f"[小红书] 核验笔记 {i + 1}/{len(candidates)}", flush=True)
            try:
                raw = client.call("get_feed_detail", {"feed_id": nid, "xsec_token": feed.get("xsecToken", "")})
                data = json.loads(raw)["data"]
                detail = data.get("note", data)
                if not (detail.get("title") or detail.get("desc")):
                    raise ValueError("缺少详情")
                date = pubday(detail.get("time"))
                if date is None:
                    raise ValueError("缺少发布日期")
                batch.details["成功"] += 1
                failures = 0
            except VerificationRequired:
                raise
            except Exception as e:
                detail = detail if isinstance(detail, dict) else {}
                batch.errors.append(f"笔记 {nid} 详情或日期缺失 {type(e).__name__}")
                batch.details["失败"] += 1
                failures += 1
                if failures == 3:
                    batch.errors.append("连续三次详情失败，停止详情请求，相关标题按待复核保留")
        try:
            ingest(batch, nid, feed["noteCard"], names, detail, date)
        except (TypeError, ValueError, AttributeError) as exc:
            batch.errors.append(f"笔记 {nid} 字段异常 {type(exc).__name__}")
    return failures >= 3


def collect(batch, client, progress=None, skip=None):
    seen = {url.rsplit('/',1)[-1] for url in batch.rows}
    batch.stop_search = False
    for name in batch.stats:
        for q in batch.plan(name):
            for order in (['最新'] if batch.smoke else ['最新','综合']):
                task=(name,q,order)
                if skip and task in skip: continue
                # 查询及其详情一起提交，验证中断不会将该查询误标为已完成。
                current=deepcopy(batch)
                print('[小红书]',q,order,flush=True)
                notes=search_one(current,client,*task)
                if len(current.errors)>len(batch.errors):
                    batch.errors=current.errors
                    batch.stop_search=True
                    if progress: progress(batch)
                    return
                fresh={nid:v for nid,v in notes.items() if nid not in seen}
                stop=verify(current,client,fresh)
                current.stats[name].setdefault('已完成查询',[]).append([q,order])
                batch.stats,batch.rows,batch.details,batch.errors=current.stats,current.rows,current.details,current.errors
                seen.update(fresh)
                if progress: progress(batch)
                if stop or batch.stop_search: return


def run(batch, progress=None):
    with service():
        collect(batch, Client(), progress)
