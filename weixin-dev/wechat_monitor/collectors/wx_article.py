# -*- coding: utf-8 -*-
"""
微信文章直读补全器（mp.weixin.qq.com）

实测结论（2026-12-15 验证）：
1. 文章页可 headless Chrome 直读，**无需登录、零反爬**（与搜狗/元宝搜索通道不同）
2. 免登录可稳定拿到：nickname(真实公众号名)、msg_title、ct(发布时间戳)、
   user_name(gh_xxx 原始ID)、msg_desc(摘要)、正文纯文本
3. 阅读量/点赞数：页面脚本 `var read_num = appmsgBarData.read_num || 0` 逻辑存在，
   但**未登录时不发统计接口请求**（抓包仅 CSS 静态资源），故恒为 0。
   登录态下会请求 getappmsgext 接口，本模块通过响应拦截拿真实数值。

用法：
    from wechat_monitor.collectors.wx_article import WechatArticleReader
    reader = WechatArticleReader(headless=True)
    reader.enrich(articles)   # 原地补充 account/publish_time/read_num/like_num 等字段
"""
import os
import re
import json
import time
import random
import logging
from datetime import datetime

log = logging.getLogger("wx_article")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DEFAULT_STATE = os.path.join(STATE_DIR, "wechat_state.json")

# 免登录即可读的页面变量 + DOM
PAGE_META_JS = """
() => {
  const r = {};
  const pick = (k) => { try { return (window[k] === undefined || window[k] === null) ? null : window[k]; } catch(e) { return null; } };
  ['nickname','msg_title','ct','user_name','msg_desc','msg_link','appmsgid','itemidx','biz'].forEach(k => { r[k] = pick(k); });

  // 统计条数据（登录态下才有值）
  try { r.appmsgBarData = window.appmsgBarData || null; } catch(e) { r.appmsgBarData = null; }

  // 正文纯文本（用于相关性校验与留档）
  // 优先取 cgiDataNew.content_noencode（正文原文，含 HTML 需去标签）
  const stripTags = (h) => {
    if (!h) return '';
    const d = document.createElement('div');
    d.innerHTML = h;
    return (d.textContent || d.innerText || '').replace(/\\s+\\n/g, '\\n').trim();
  };
  let contentText = '';
  let imgCount = 0;
  try {
    if (window.cgiDataNew && window.cgiDataNew.content_noencode) {
      const raw = String(window.cgiDataNew.content_noencode);
      imgCount = (raw.match(/<img/gi) || []).length;
      contentText = stripTags(raw);
    }
  } catch(e) {}
  const content = document.getElementById('js_content');
  if (!contentText && content) contentText = content.innerText.trim();
  // 纯图片文章正文文本为空属正常，用图片数补偿
  r.content_text = contentText;
  r.content_len = contentText.length;
  r.content_img_count = imgCount;
  r.content_source = contentText ? 'cgiDataNew' : (imgCount ? 'images_only' : 'none');

  // 额外元信息（cgiDataNew 里的更权威字段）
  try {
    const c = window.cgiDataNew || {};
    r.cdn_title = c.title || null;
    r.author = c.author || null;
    r.alias = c.alias || null;          // 公众号微信号
    r.create_time = c.create_time || null;
    r.ori_create_time = c.ori_create_time || null;
    r.source_url = c.source_url || null;
  } catch(e) {}

  // 公众号名兜底：DOM
  const nameEl = document.getElementById('js_name') || document.querySelector('.rich_media_meta_nickname');
  r.dom_nickname = nameEl ? nameEl.textContent.trim() : '';

  // 发布时间兜底：DOM 文本
  const timeEl = document.getElementById('publish_time') || document.querySelector('.rich_media_meta_text');
  r.dom_time = timeEl ? timeEl.textContent.trim() : '';

  const body = document.body ? document.body.innerText : '';
  r.body_len = body.length;
  // 失效判定（优先看明确提示词；正文懒加载时 body_len 偏小属正常，不能据此判 empty）
  r.status = 'ok';
  if (/该内容已被发布者删除/.test(body)) r.status = 'deleted';
  else if (/此内容因违规无法查看/.test(body)) r.status = 'violation';
  else if (/参数错误|环境异常|该公众号已迁移/.test(body.slice(0, 800))) r.status = 'error';
  else if (!r.msg_title && !r.nickname && !r.dom_nickname) r.status = 'empty';
  return r;
}
"""



def _fmt_num(s):
    """'1.2万' / '1,234' / 1234 -> int"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return int(s)
    s = str(s).strip().replace(",", "")
    if not s:
        return None
    m = re.match(r"([\d.]+)\s*万", s)
    if m:
        return int(float(m.group(1)) * 10000)
    m = re.search(r"(\d+)", s)
    return int(m.group(1)) if m else None


def normalize_url(url):
    """规范化微信文章链接，去掉追踪参数，保留定位参数"""
    if not url:
        return url
    url = url.strip()
    # 短链 /s/xxxxx 直接保留
    if re.search(r"mp\.weixin\.qq\.com/s/[A-Za-z0-9_-]+", url):
        return url.split("#")[0]
    # 长链保留关键参数
    m = re.search(r"mp\.weixin\.qq\.com/s\?(.+)$", url)
    if not m:
        return url
    qs = m.group(1).split("#")[0]
    keep = []
    for part in qs.split("&"):
        k = part.split("=")[0]
        if k in ("__biz", "mid", "idx", "sn", "chksm"):
            keep.append(part)
    return "https://mp.weixin.qq.com/s?" + "&".join(keep) if keep else url


def is_permanent(url):
    """是否为永久链接（含 __biz/mid/idx/sn，可长期直读）"""
    return "__biz=" in (url or "") and "mid=" in (url or "")


class WechatArticleReader:
    """微信文章直读补全器"""

    def __init__(self, timeout_ms=45000, headless=True, state_file=None):
        self.timeout_ms = timeout_ms
        self.headless = headless
        self.state_file = state_file or DEFAULT_STATE

    @property
    def has_login_state(self):
        return os.path.exists(self.state_file)

    # ---------------- 对外主入口 ----------------
    def enrich(self, articles, progress_cb=None, delay=(1.2, 2.5)):
        """为文章列表补充字段（原地修改并返回）

        补充字段：
          account      真实公众号名
          wx_id        gh_xxx 原始ID
          publish_time 精确发布时间 'YYYY-MM-DD HH:MM'
          publish_ts   发布时间戳
          title_wx     微信侧标题（比搜索摘要更准）
          desc         文章摘要
          read_num     阅读量（需登录态，否则 None）
          like_num     点赞数（需登录态，否则 None）
          content_text 页面可读正文
          status       ok / deleted / violation / error / empty
        """
        targets = [a for a in articles if self._is_wx(a.get("url"))]
        if not targets:
            log.info("无微信文章需补全")
            return articles

        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=self.headless)
            try:
                ctx_kwargs = {"user_agent": UA, "locale": "zh-CN",
                              "viewport": {"width": 1440, "height": 900}}
                if self.has_login_state:
                    ctx_kwargs["storage_state"] = self.state_file
                    log.info("已加载微信登录态: %s", self.state_file)
                else:
                    log.info("未登录：阅读量/点赞数将无法获取")
                ctx = browser.new_context(**ctx_kwargs)
                page = ctx.new_page()
                page.set_default_timeout(self.timeout_ms)

                for i, art in enumerate(targets):
                    if progress_cb:
                        progress_cb(i + 1, len(targets), art)
                    self._read_one(page, art)
                    page.wait_for_timeout(random.randint(int(delay[0] * 1000),
                                                         int(delay[1] * 1000)))
                ctx.close()
            finally:
                browser.close()
        return articles

    # ---------------- 单篇读取 ----------------
    def _read_one(self, page, art):
        raw_url = art.get("url") or ""
        url = normalize_url(raw_url)
        art["url"] = url

        stats = {"read_num": None, "like_num": None}
        handler = self._make_stats_handler(stats)
        page.on("response", handler)

        try:
            # 第三方资源可能拖延 DOMContentLoaded，正文已就绪时即可提取。
            from playwright.sync_api import TimeoutError as PlaywrightTimeout
            page.goto(url, wait_until="commit", timeout=self.timeout_ms)
            try:
                page.wait_for_selector("#js_name, #js_content, #activity-name",
                                       state="attached", timeout=12000)
            except PlaywrightTimeout:
                pass  # 仍需判断删除、失效等没有正文的页面
            page.wait_for_timeout(2600 + random.randint(0, 900))
            meta = None
            for attempt in range(3):
                try:
                    meta = page.evaluate(PAGE_META_JS)
                    if meta.get("status") == "empty" and attempt < 2:
                        page.wait_for_timeout(2000)
                        continue
                    break
                except Exception as e:
                    # 执行上下文被销毁 = 页面正在跳转，等一下重试
                    if "context was destroyed" in str(e) or "navigation" in str(e):
                        log.debug("页面跳转中，重试 %s", attempt + 1)
                        page.wait_for_timeout(2500)
                        continue
                    raise
            if meta is None:
                # 最后兜底：等 load 完成后重取
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(2000)
                meta = page.evaluate(PAGE_META_JS)

            # 正文兜底：cgiDataNew 取不到时，才尝试 DOM（老版页面结构）
            if meta.get("status") == "ok" and not meta.get("content_text"):
                try:
                    extra = page.evaluate("""() => {
                      const c = document.getElementById('js_content');
                      return c ? c.innerText.trim() : '';
                    }""")
                    if extra:
                        meta["content_text"] = extra
                        meta["content_len"] = len(extra)
                        meta["content_source"] = "dom"
                except Exception as e:
                    log.debug("正文兜底失败: %s", str(e)[:80])
        except Exception as e:
            log.warning("直读失败 %s: %s", url[:70], str(e)[:120])
            art["status"] = "error"
            art["error"] = str(e)[:200]
            self._safe_off(page, handler)
            return
        finally:
            pass

        self._safe_off(page, handler)

        art["status"] = meta.get("status", "ok")
        art["account"] = meta.get("nickname") or meta.get("dom_nickname") or art.get("account") or ""
        art["wx_id"] = meta.get("user_name") or ""
        art["title_wx"] = meta.get("msg_title") or ""
        art["desc"] = meta.get("msg_desc") or ""
        art["content_text"] = meta.get("content_text") or ""
        art["content_len"] = meta.get("content_len") or 0
        art["content_img_count"] = meta.get("content_img_count") or 0
        art["content_source"] = meta.get("content_source") or "none"

        # 搜狗临时链接跳转后的最终 URL（可能是永久链接）
        try:
            final_url = page.url
            if final_url and final_url != url:
                art["final_url"] = final_url
                if is_permanent(final_url):
                    art["url"] = normalize_url(final_url)
                    art["permanent"] = True
        except Exception:
            pass

        # 精确发布时间：优先 cgiDataNew.ori_create_time（原始发布时间），其次 ct
        ct = meta.get("ori_create_time") or meta.get("create_time") or meta.get("ct")
        if ct:
            try:
                ts = int(ct)
                art["publish_ts"] = ts
                art["publish_time"] = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
            except (ValueError, TypeError, OSError):
                art["publish_ts"] = None
                art["publish_time"] = meta.get("dom_time") or ""
        else:
            art["publish_ts"] = None
            art["publish_time"] = meta.get("dom_time") or ""

        art["author"] = meta.get("author") or ""
        art["wx_alias"] = meta.get("alias") or ""

        # 阅读量 / 点赞数：优先接口拦截，其次 appmsgBarData
        read_num = stats["read_num"]
        like_num = stats["like_num"]
        bar = meta.get("appmsgBarData")
        if self.has_login_state and isinstance(bar, dict):
            if read_num is None:
                read_num = _fmt_num(bar.get("read_num"))
            if like_num is None:
                like_num = _fmt_num(bar.get("like_num"))
        art["read_num"] = read_num
        art["like_num"] = like_num
        art["stats_available"] = bool(read_num is not None or like_num is not None)

        # 标题以微信侧为准
        if art["title_wx"]:
            art["title"] = art["title_wx"]

        log.info("直读 OK | %s | %s | 赞=%s 阅=%s",
                 (art["account"] or "?")[:20], art["publish_time"] or "?",
                 like_num, read_num)

    # ---------------- 统计接口拦截 ----------------
    @staticmethod
    def _make_stats_handler(stats):
        def handler(resp):
            u = resp.url
            if "getappmsgext" not in u and "appmsgstat" not in u:
                return
            try:
                body = resp.text()
            except Exception:
                return
            try:
                data = json.loads(body)
            except Exception:
                # 尝试从 JSONP 里抠
                m = re.search(r"\{.*\}", body, re.S)
                if not m:
                    return
                try:
                    data = json.loads(m.group(0))
                except Exception:
                    return
            if not isinstance(data, dict):
                return
            rd = data.get("read_num", data.get("readNum"))
            lk = data.get("like_num", data.get("likeNum"))
            if rd is not None:
                stats["read_num"] = _fmt_num(rd)
            if lk is not None:
                stats["like_num"] = _fmt_num(lk)
        return handler

    @staticmethod
    def _safe_off(page, handler):
        try:
            page.remove_listener("response", handler)
        except Exception:
            pass

    @staticmethod
    def _is_wx(url):
        return bool(url) and "mp.weixin.qq.com" in url
