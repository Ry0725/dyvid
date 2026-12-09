# -*- coding: utf-8 -*-
"""抖音登录态：查询当前 profile 是否已登录，以及扫码登录。"""
from __future__ import annotations

import os
import time
import urllib.request
from pathlib import Path

import paths as _paths

TOOLS = _paths.TOOLS
TMPDIR = _paths.TMP
TMPDIR.mkdir(parents=True, exist_ok=True)
# Playwright 用系统 TEMP 建临时目录，必须改到工作区，否则 pythonw 下 EPERM
os.environ["TEMP"] = str(TMPDIR)
os.environ["TMP"] = str(TMPDIR)

PROFILE = _paths.PROFILE
AVATAR = _paths.AVATAR
HOME = "https://www.douyin.com/"

JS_PROFILE = r"""
() => {
  const h1 = document.querySelector('h1');
  const imgs = Array.from(document.querySelectorAll('img'));
  const av = imgs.find(i => (i.alt || '').includes('头像')) || imgs.find(i => (i.src || '').includes('aweme-avatar'));
  return {
    url: location.href,
    name: h1 ? h1.innerText.trim() : '',
    avatar: av ? av.src : '',
    hasLoginBtn: !!Array.from(document.querySelectorAll('button,div,span')).find(e => (e.innerText||'').trim() === '登录')
  };
}
"""


def _ctx(p, headless: bool):
    return p.chromium.launch_persistent_context(
        str(PROFILE), channel="msedge", headless=headless,
        viewport={"width": 1280, "height": 860},
        args=["--disable-blink-features=AutomationControlled"],
    )


def status(timeout_ms: int = 6000) -> dict:
    """返回 {logged_in, nickname, avatar, url}。"""
    from playwright.sync_api import sync_playwright

    import pwlock

    try:
        with pwlock.LOCK:
            with sync_playwright() as p:
                ctx = _ctx(p, headless=True)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto("https://www.douyin.com/user/self", wait_until="domcontentloaded")
                page.wait_for_timeout(timeout_ms)
                data = page.evaluate(JS_PROFILE)
                ctx.close()
    except Exception as exc:
        return {"logged_in": False, "nickname": "", "avatar": "", "error": f"{type(exc).__name__}: {exc}"}

    name = (data.get("name") or "").strip()
    logged = bool(name) and not data.get("hasLoginBtn") and "login" not in (data.get("url") or "")
    out = {"logged_in": logged, "nickname": name, "avatar": data.get("avatar") or "", "url": data.get("url") or ""}
    if logged and out["avatar"]:
        try:
            req = urllib.request.Request(out["avatar"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                AVATAR.write_bytes(r.read())
            out["avatar_file"] = str(AVATAR)
        except Exception:
            pass
    return out


def logout() -> bool:
    """清掉本地登录态（Cookie），之后重新登录就是另一个账号。"""
    from playwright.sync_api import sync_playwright

    import pwlock

    with pwlock.LOCK:
        with sync_playwright() as p:
            try:
                ctx = _ctx(p, headless=True)
                ctx.clear_cookies()
                ctx.close()
                return True
            except Exception:
                return False


def login(wait_seconds: int = 180) -> bool:
    """打开可见浏览器让用户扫码，登录成功后返回 True。"""
    from playwright.sync_api import sync_playwright

    import pwlock

    with pwlock.LOCK:
        with sync_playwright() as p:
            ctx = _ctx(p, headless=False)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(HOME, wait_until="domcontentloaded")
            page.wait_for_timeout(3500)
            for sel in ('[data-e2e="login-button"]', 'button:has-text("登录")', 'span:has-text("登录")'):
                try:
                    el = page.query_selector(sel)
                    if el:
                        el.click(timeout=2500)
                        break
                except Exception:
                    continue

            deadline = time.time() + wait_seconds
            ok = False
            while time.time() < deadline:
                try:
                    names = {c["name"] for c in ctx.cookies("https://www.douyin.com")}
                except Exception:
                    names = set()
                if "sessionid" in names or "sessionid_ss" in names or "sid_tt" in names:
                    ok = True
                    break
                try:
                    page.wait_for_timeout(2000)
                except Exception:
                    break
            ctx.close()
            return ok
