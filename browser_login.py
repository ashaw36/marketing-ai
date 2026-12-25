"""Open a visible Playwright browser for a human to log in.

The script never accepts a password or cookie on the command line. The user
logs in at the platform, completes any verification, then presses Enter. The
persistent profile stays on this machine under BROWSER_PROFILE_ROOT.
"""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

PLATFORMS = {
    '抖音': 'https://creator.douyin.com/creator-micro/content/upload',
    '小红书': 'https://creator.xiaohongshu.com/publish/publish',
    '视频号': 'https://channels.weixin.qq.com/platform/post/create',
    '快手': 'https://cp.kuaishou.com/article/publish/video',
}
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')

def main():
    parser = argparse.ArgumentParser(description='用可见浏览器完成一个发布账号的人工登录')
    parser.add_argument('--platform', choices=PLATFORMS, required=True)
    parser.add_argument('--profile', required=True, help='与工作台中登记的浏览器资料名称一致')
    args = parser.parse_args()
    if not NAME.fullmatch(args.profile):
        raise SystemExit('profile 只能包含字母、数字、点、下划线和短横线')
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit('缺少 Playwright。请先安装 requirements-playwright.txt 中的依赖，并安装 Chromium。')
    data_root = Path(os.getenv('FLOW_DATA') or (Path(__file__).resolve().parent / 'data')).resolve()
    root = Path(os.getenv('BROWSER_PROFILE_ROOT') or (data_root / 'browser-profiles')).resolve()
    path = (root / args.profile).resolve()
    if not path.is_relative_to(root):
        raise SystemExit('浏览器资料路径无效')
    path.mkdir(parents=True, exist_ok=True)
    print('浏览器会显示真实平台页面。请只在本人有权管理的账号中登录。')
    print('请不要把密码、短信验证码或 Cookie 发给任何人。完成登录和平台验证后回到此窗口按 Enter。')
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(str(path), headless=False)
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(PLATFORMS[args.platform], wait_until='domcontentloaded', timeout=60000)
        input('完成登录后按 Enter 保存本机浏览器资料并关闭窗口…')
        context.close()
    print(f'已保存到本机资料目录：{path}')

if __name__ == '__main__':
    main()
