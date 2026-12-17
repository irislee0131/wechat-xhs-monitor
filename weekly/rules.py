"""仅处理查询、主体归属和风险词，不导入浏览器或原项目的命令行。"""
import re
import unicodedata


RISK = re.compile(
    r"被罚|罚款|处罚|违规|违法|起诉|诉讼|涉案|被执行|失信|"
    r"逾期|不良|违约|爆雷|暴雷|挤兑|投诉|举报|立案|调查|"
    r"风险暴露|重大风险|资金链|欠薪|裁员")
GENERIC = re.compile(r"各大银行|各银行|多家银行|银行业|银行最新|银行名单|利率表|排行榜|一览|汇总|盘点")
BANK = r"(?:浦发(?:银行)?|上海浦东发展银行(?:股份有限公司)?|spdb)"


def normalize(s):
    return "".join(unicodedata.normalize("NFKC", s).casefold().split())


def city(name):
    m = re.fullmatch(r"浦发银行([\u4e00-\u9fff]{2,8})分行", name)
    return m.group(1) if m else None


def queries(cfg, name, channel):
    terms = [name]
    c = city(name)
    if c:
        if channel == "微信":
            terms.extend([f"浦发银行 {c}", f"浦发 {c} 贷款", f"{name} 投诉", f"浦发银行 {c} 处罚"])
        else:
            terms.extend([f"浦发{c}分行", f"浦发银行{c}"])
    terms.extend(cfg["profiles"].get(name, {}).get("queries", []))
    return list(dict.fromkeys(terms))


def relevance(cfg, name, title, body):
    heading = normalize(title)
    text = heading + "\n" + normalize(body)
    profile = cfg["profiles"].get(name, {})
    explicit = any(normalize(k) in text for k in profile.get("match", []))
    c = city(name)
    if c and not explicit:
        if c in text and re.search(BANK, text):
            if GENERIC.search(title) and name not in heading:
                return "待复核"
            # 城市与银行须在同一段，避免将“浦发深圳分行，广州…”误判为广州分行。
            if re.search(BANK + c + "|" + c + BANK, text) and (
                    re.search(BANK, heading) or c + "分行" in heading):
                return "相关"
            return "待复核"
    elif explicit or normalize(name) in text:
        if name == "珠海华发集团" and re.search("华发商都|华发商厦", text):
            return "商业体/项目"
        return "相关"
    if any(normalize(k) in text for k in profile.get("queries", [])):
        return "待复核"
    return None


def official_account(name, article):
    account = normalize(article.get("account") or "")
    if not city(name):
        return normalize(name) in account
    identifiers = " ".join(article.get(k) or "" for k in ("wx_alias", "wx_id"))
    return bool(re.search(BANK, account) or re.search("spdb|pfyh|pudong", identifiers, re.I))
