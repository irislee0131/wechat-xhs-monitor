# -*- coding: utf-8 -*-
"""
微信公众号文章搜索采集器

核心突破（2026-12-15 实测验证）：
桌面 UA 访问搜狗微信搜索 / 元宝搜索都会被 IP 级验证码拦截（antip=new_hd），
但**微信内置浏览器 UA（MicroMessenger）+ 移动端视口**可正常拿到结果：
  - weixin.sogou.com（搜狗微信搜索）：400+ 微信链接
  - so.qq.com（元宝搜索公众号 tab）：240+ 微信链接，且带完整 __biz/mid/idx/sn

双源设计：元宝优先（信源全、带时间筛选），搜狗兜底（相关度排序）。
"""
import re
import time
import random
import logging
from urllib.parse import quote, urlparse, parse_qs, unquote

log = logging.getLogger("wx_search")

# 关键：微信内置浏览器 UA，这是绕过反爬的钥匙
WECHAT_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
             "MicroMessenger/8.0.49(0x18003128) NetType/WIFI Language/zh_CN")

DESKTOP_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

MOBILE_VIEWPORT = {"width": 390, "height": 844}


def clean_wx_url(u):
    """还原 HTML 实体、去掉追踪参数，得到可用于直读的规范链接"""
    if not u:
        return ""
    u = u.replace("&amp;", "&").strip()
    if u.startswith("//"):
        u = "https:" + u
    if u.startswith("http://mp.weixin"):
        u = "https://" + u[len("http://"):]
    # 搜狗的 src=11&timestamp=...&signature=... 是临时签名，直读会失效，
    # 但保留它作为线索；优先返回带 __biz/mid/idx/sn 的永久链接
    if "__biz" in u:
        keep = []
        for part in u.split("?", 1)[-1].split("&"):
            k = part.split("=")[0]
            if k in ("__biz", "mid", "idx", "sn", "chksm"):
                keep.append(part)
        if keep:
            return "https://mp.weixin.qq.com/s?" + "&".join(keep)
    return u.split("#")[0]


def is_permanent_url(u):
    """是否为永久链接（含 __biz/mid/idx/sn，可长期直读）"""
    return "__biz=" in (u or "") and "mid=" in (u or "")


# ---------------- 元宝搜索（so.qq.com）----------------
SOQQ_EXTRACT_JS = """
() => {
  const out = [];
  const seen = new Set();
  const isTime = (s) => /^(\\d+\\s*(天|小时|分钟|周|月|年)前|\\d{4}-\\d{2}-\\d{2}|\\d{1,2}月\\d{1,2}日|刚刚|昨天|今天)$/.test(s);
  const isDomain = (s) => /^(https?:)?\\/\\//.test(s) || /weixin\\.qq\\.com/.test(s);

  // 用 data-log 的 linkid 定位，比拆 innerText 稳定（多词查询时 innerText 会丢换行）
  const pick = (card, id) => {
    const els = card.querySelectorAll('a[data-log]');
    for (const el of els) {
      const lg = el.getAttribute('data-log') || '';
      if (lg.indexOf('"linkid":"' + id + '"') >= 0) return el;
    }
    return null;
  };

  document.querySelectorAll('article.result-card').forEach(card => {
    const aTitle = pick(card, 'title');
    const aSource = pick(card, 'source');
    const aSummary = pick(card, 'summary');
    // 真实文章链接：优先取含 mp.weixin 的 href
    let url = '';
    card.querySelectorAll('a[href]').forEach(a => {
      if (!url && /mp\\.weixin\\.qq\\.com/.test(a.href)) url = a.href;
    });
    if (!url) return;
    if (seen.has(url)) return;
    seen.add(url);

    const title = aTitle ? aTitle.textContent.trim() : '';
    if (!title) return;

    // source 锚点内：账号名 / 域名 / 日期 三个 span
    let account = '';
    let timeStr = '';
    if (aSource) {
      const spans = Array.from(aSource.querySelectorAll('span'))
        .map(s => (s.textContent || '').trim()).filter(Boolean);
      for (const s of spans) {
        if (isDomain(s)) continue;
        if (!timeStr && isTime(s)) { timeStr = s; continue; }
        if (!account) account = s;
      }
      if (!account && !timeStr) {
        const raw = aSource.textContent.trim();
        const m = raw.match(/^(.+?)(https?:\\/\\/\\S+?)?(\\d{4}-\\d{2}-\\d{2}|\\d{1,2}月\\d{1,2}日|\\d+\\s*[天小时分钟周月年]前|刚刚)?$/);
        if (m) { account = (m[1] || '').trim(); timeStr = (m[3] || '').trim(); }
      }
    }

    const snippet = aSummary ? aSummary.textContent.trim().slice(0, 300) : '';

    out.push({
      title: title,
      url: url,
      account: account,
      time_str: timeStr,
      snippet: snippet,
      raw_text: (card.innerText || '').trim().slice(0, 500)
    });
  });
  return out;
}
"""


class YuanbaoCollector:
    """元宝搜索（so.qq.com）公众号文章采集器 —— 微信 UA 绕过反爬"""

    def __init__(self, timeout_ms=45000, headless=True):
        self.timeout_ms = timeout_ms
        self.headless = headless

    def search(self, keyword, scrolls=2, wait_ms=6000):
        return self.search_many([keyword], scrolls=scrolls, wait_ms=wait_ms)

    def search_many(self, keywords, scrolls=2, wait_ms=6000, gap=(2.5, 4.5),
                    retries=2):
        """批量搜索多个查询词，复用同一浏览器上下文（比逐个 search 快得多）

        每个结果会带上 query 字段，标明是哪个查询词命中的。
        首个查询常因会话冷启动返回 0 条，自动重试。
        """
        from playwright.sync_api import sync_playwright

        self.query_counts = {}
        self.blocked = False
        results = []
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=self.headless)
            try:
                ctx = browser.new_context(
                    user_agent=WECHAT_UA, locale="zh-CN",
                    viewport=MOBILE_VIEWPORT, is_mobile=True,
                    has_touch=True, device_scale_factor=2)
                page = ctx.new_page()
                page.set_default_timeout(self.timeout_ms)

                for qi, keyword in enumerate(keywords, 1):
                    url = (f"https://so.qq.com/isearch?tab=weixin_article"
                           f"&query={quote(keyword)}")
                    items = []
                    for attempt in range(retries + 1):
                        if attempt:
                            log.info("元宝 [%s] 重试 %s", keyword, attempt)
                            page.wait_for_timeout(3000 + attempt * 2000)
                        log.info("元宝 [%s/%s] GET %s", qi, len(keywords), url[:100])
                        try:
                            page.goto(url, wait_until="commit", timeout=60000)
                        except Exception as e:
                            log.warning("元宝查询[%s]失败: %s", keyword, str(e)[:100])
                            continue
                        page.wait_for_timeout(wait_ms + attempt * 1500)

                        if self._blocked(page):
                            self.blocked = True
                            log.warning("元宝搜索触发验证码，放弃本通道")
                            items = None
                            break

                        # 滚动加载更多
                        for i in range(scrolls):
                            page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
                            page.wait_for_timeout(1800 + random.randint(0, 800))

                        try:
                            items = page.evaluate(SOQQ_EXTRACT_JS)
                            if items or page.get_by_text(
                                re.compile("未找到相关|没有找到相关|暂无相关|无相关结果")
                            ).count():
                                self.query_counts[keyword] = len(items)
                                break
                        except Exception as e:
                            log.warning("元宝解析失败[%s]: %s", keyword, str(e)[:100])
                            items = []
                        if items:
                            break

                    if items is None:
                        break
                    log.info("元宝 [%s] 解析 %s 条", keyword, len(items))

                    for it in items:
                        u = clean_wx_url(it.get("url", ""))
                        if not u or "weixin.qq.com" not in u:
                            continue
                        results.append({
                            "keyword": keyword,
                            "query": keyword,
                            "title": (it.get("title") or "").strip(),
                            "url": u,
                            "account": (it.get("account") or "").strip(),
                            "time_str": (it.get("time_str") or "").strip(),
                            "snippet": (it.get("snippet") or "").strip()[:300],
                            "raw_text": it.get("raw_text") or "",
                            "source": "元宝搜索",
                            "permanent": is_permanent_url(u),
                        })

                    if qi < len(keywords):
                        page.wait_for_timeout(random.randint(int(gap[0] * 1000),
                                                             int(gap[1] * 1000)))
                ctx.close()
            finally:
                browser.close()

        return self._dedup(results)

    @staticmethod
    def _blocked(page):
        try:
            u = page.url
            return any(k in u for k in ("captcha", "antispider", "verify"))
        except Exception:
            return False

    @staticmethod
    def _dedup(items):
        """按 URL 去重；同一文章被多个查询词命中时，合并 queries 列表"""
        index, out = {}, []
        for a in items:
            k = a.get("url")
            if not k:
                continue
            q = a.get("query") or a.get("keyword") or ""
            if k in index:
                prev = out[index[k]]
                qs = prev.setdefault("queries", [])
                if q and q not in qs:
                    qs.append(q)
                continue
            index[k] = len(out)
            a["queries"] = [q] if q else []
            out.append(a)
        return out


# ---------------- 搜狗微信搜索 ----------------
# 搜狗移动端会重定向到新版 www.sogou.com/iweixin，DOM 为 CSS Modules 混淆类名，
# 不能依赖固定 class，改用「结构 + 文本特征」定位。
SOGOU_EXTRACT_JS = """
() => {
  const out = [];
  const seen = new Set();
  const isTime = (s) => /^(\\d{4}-\\d{2}-\\d{2}|\\d{1,2}月\\d{1,2}日|\\d+\\s*[天小时分钟周月年]前|刚刚)$/.test(s);

  // 以每个 mp.weixin 链接为锚点，向上找到包含标题+公众号+时间的卡片容器
  document.querySelectorAll('a[href*="mp.weixin.qq.com"]').forEach(a => {
    const url = a.href;
    if (seen.has(url)) return;

    // 向上爬 4 层找卡片
    let card = a;
    for (let i = 0; i < 4 && card.parentElement; i++) {
      card = card.parentElement;
      if (card.innerText && card.innerText.length > 40) break;
    }
    const text = card.innerText || '';
    const lines = text.split('\\n').map(s => s.trim()).filter(Boolean);
    if (lines.length < 2) return;

    // 标题：最长的一行（排除摘要，摘要通常更长但含标点密集）
    let title = '';
    let account = '';
    let timeStr = '';
    for (const ln of lines) {
      if (isTime(ln)) { if (!timeStr) timeStr = ln; continue; }
      if (/weixin\\.qq\\.com|点击蓝字|关注我们/.test(ln)) continue;
      if (!title && ln.length >= 8 && ln.length <= 80) { title = ln; continue; }
    }
    // 公众号名：含日期的那一行去掉日期部分
    for (const ln of lines) {
      const m = ln.match(/^(.+?)(\\d{4}-\\d{2}-\\d{2}|\\d{1,2}月\\d{1,2}日)$/);
      if (m) { account = m[1].trim(); if (!timeStr) timeStr = m[2]; break; }
    }
    if (!title) return;
    seen.add(url);
    out.push({
      title: title,
      url: url,
      account: account,
      time_str: timeStr,
      lines: lines.slice(0, 8),
      raw_text: text.trim().slice(0, 400)
    });
  });
  return out;
}
"""


class SogouWechatCollector:
    """搜狗微信搜索采集器 —— 微信 UA 绕过反爬"""

    def __init__(self, timeout_ms=45000, headless=True):
        self.timeout_ms = timeout_ms
        self.headless = headless

    def search(self, keyword, pages=1, wait_ms=6000):
        from playwright.sync_api import sync_playwright

        results = []
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=self.headless)
            try:
                ctx = browser.new_context(
                    user_agent=WECHAT_UA, locale="zh-CN",
                    viewport=MOBILE_VIEWPORT, is_mobile=True,
                    has_touch=True, device_scale_factor=2)
                page = ctx.new_page()
                page.set_default_timeout(self.timeout_ms)

                for pg in range(1, pages + 1):
                    url = (f"https://weixin.sogou.com/weixin?type=2"
                           f"&query={quote(keyword)}&ie=utf8&s_from=input&page={pg}")
                    log.info("搜狗 GET %s", url[:100])
                    try:
                        page.goto(url, wait_until="commit", timeout=60000)
                    except Exception as e:
                        log.warning("搜狗第%s页失败: %s", pg, str(e)[:100])
                        break
                    page.wait_for_timeout(wait_ms + random.randint(0, 1200))

                    if self._blocked(page):
                        log.warning("搜狗触发验证码，停止")
                        break

                    items = page.evaluate(SOGOU_EXTRACT_JS)
                    log.info("搜狗第%s页 解析 %s 条", pg, len(items))
                    if not items:
                        break

                    for it in items:
                        u = clean_wx_url(it.get("url", ""))
                        if not u:
                            continue
                        results.append({
                            "keyword": keyword,
                            "title": (it.get("title") or "").strip(),
                            "url": u,
                            "account": (it.get("account") or "").strip(),
                            "time_str": (it.get("time_str") or "").strip(),
                            "lines": it.get("lines") or [],
                            "raw_text": it.get("raw_text") or "",
                            "source": "搜狗微信",
                            "permanent": is_permanent_url(u),
                        })
                    if pg < pages:
                        time.sleep(random.uniform(2, 4))
                ctx.close()
            finally:
                browser.close()

        return self._dedup(results)

    @staticmethod
    def _blocked(page):
        try:
            u = page.url
            return any(k in u for k in ("captcha", "antispider", "verify"))
        except Exception:
            return False

    @staticmethod
    def _dedup(items):
        seen, out = set(), []
        for a in items:
            k = a.get("url")
            if k and k not in seen:
                seen.add(k)
                out.append(a)
        return out
