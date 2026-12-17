"""人工验证入口。仅打开当前采集器的首个未完成搜索，不操作或提交验证。"""
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from .core import ROOT,load
from .recheck import restore,read,latest_notes

def open_verification(service,folder):
    from playwright.sync_api import sync_playwright
    if service.name!='xiaohongshu-mcp' or not (service/'xiaohongshu-mcp.exe').is_file():
        raise ValueError('请指定正在运行的小红书采集器目录')
    if folder.parent!=ROOT/'reports/run':
        raise ValueError('周报目录不匹配')
    batch=restore('小红书',load(folder/'config.json'),latest_notes(folder))
    pending=[q for name,stats in batch.stats.items() for q in batch.plan(name)[stats['搜索成功']//2:]]
    if not pending:
        raise ValueError('没有待补查询')
    # 与原服务使用同一个本地登录文件；仅本机内存使用，不回写、不导出。
    cookies=[]
    saved=read(service/'cookies.json')
    if isinstance(saved,dict):
        saved=saved.get('cookies',[])
    for c in saved:
        if not isinstance(c,dict): continue
        domain=c.get('domain','').lower().lstrip('.')
        if domain=='xiaohongshu.com' or domain.endswith('.xiaohongshu.com'):
            cookies.append({k:c[k] for k in ('name','value','domain','path','secure','httpOnly') if k in c})
    if not cookies:
        raise ValueError('后台未登录')
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="chrome",headless=False,args=['--proxy-server=direct://'])
        context=browser.new_context(no_viewport=True)
        context.add_cookies(cookies)
        page=context.new_page()
        print('打开采集器人工验证窗口',pending[0],flush=True)
        page.goto('https://www.xiaohongshu.com/search_result?'+urlencode(dict(keyword=pending[0],source='web_search_result_notes',type='51')),wait_until='commit',timeout=60000)
        deadline=time.monotonic()+900
        while browser.is_connected() and not page.is_closed() and time.monotonic()<deadline:
            time.sleep(1)
            if not browser.contexts or not context.pages: break
        if browser.is_connected(): browser.close()

if __name__=='__main__':
    try: open_verification(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
    except Exception as exc:
        sys.exit('验证窗口已退出 '+type(exc).__name__)
