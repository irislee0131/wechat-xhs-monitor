# -*- coding: utf-8 -*-
"""
辅助工具：有头浏览器登录微信，保存登录态，供阅读量抓取使用。

用法:
    python -m wechat_monitor.login

打开浏览器后，手机微信扫码登录任意一篇微信文章页（或 mp.weixin.qq.com），
登录完成后按回车，登录态会保存到 data/wechat_state.json。
之后 WechatHotFetcher 会自动加载该登录态，即可抓到阅读量。
"""
import os
from playwright.sync_api import sync_playwright

STATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
STATE_FILE = os.path.join(STATE_DIR, "wechat_state.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def main():
    os.makedirs(STATE_DIR, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        ctx = browser.new_context(user_agent=UA, locale="zh-CN")
        page = ctx.new_page()
        # 打开一篇文章（示例链接，可在浏览器里自行导航到任意文章）
        page.goto("https://mp.weixin.qq.com/s?__biz=MzA5NTExMzU5OQ==&mid=2650000000&idx=1&sn=test", wait_until="domcontentloaded")
        print("=" * 50)
        print("浏览器已打开。请操作：")
        print("1. 在浏览器中打开任意一篇微信文章（可从公众号会话里复制链接粘贴到地址栏）")
        print("2. 如提示登录，用手机微信扫码登录")
        print("3. 确认文章页面右下角能看到「阅读 xx」后，回到本窗口按回车")
        print("=" * 50)
        input("登录完成后按回车保存登录态...")
        ctx.storage_state(path=STATE_FILE)
        print(f"登录态已保存: {STATE_FILE}")
        browser.close()


if __name__ == "__main__":
    main()
