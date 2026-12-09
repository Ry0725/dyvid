# -*- coding: utf-8 -*-
"""抓取「我的收藏」列表：id / 标题 / 作者 / 封面 / 时长，并把封面缓存到本地。"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from pathlib import Path

import paths as _paths

TOOLS = _paths.TOOLS
TMPDIR = _paths.TMP
TMPDIR.mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = str(TMPDIR)
os.environ["TMP"] = str(TMPDIR)

PROFILE = _paths.PROFILE
CACHE = _paths.FAV_CACHE
COVERS = _paths.COVERS
FAV_URL = "https://www.douyin.com/user/self?showTab=favorite_collection"

JS_ITEMS = r"""
() => {
  const out = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href*="/video/"]')) {
    const m = (a.href || '').match(/\/video\/(\d+)/);
    if (!m) continue;
    const id = m[1];
    if (seen.has(id)) continue;
    const box = a.closest('li') || a.parentElement || a;
    const img = box.querySelector('img');
    const cover = img ? (img.currentSrc || img.src || img.getAttribute('data-src') || '') : '';
    const text = (a.getAttribute('aria-label') || box.innerText || '').trim().replace(/\s+/g, ' ');
    const dur = (box.innerText || '').match(/\b(\d{1,2}:\d{2})\b/);
    seen.add(id);
    out.push({id, url: 'https://www.douyin.com/video/' + id, cover, text, duration: dur ? dur[1] : ''});
  }
  return out;
}
"""


def _ctx(p, headless=True):
    return p.chromium.launch_persistent_context(
        str(PROFILE), channel="msedge", headless=headless,
        viewport={"width": 1440, "height": 1000},
        args=["--disable-blink-features=AutomationControlled"],
    )


def fetch(limit: int = 24) -> list[dict]:
    from playwright.sync_api import sync_playwright

    import pwlock

    COVERS.mkdir(parents=True, exist_ok=True)
    with pwlock.LOCK:
        with sync_playwright() as p:
            ctx = _ctx(p)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(FAV_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(2200)
            items: dict[str, dict] = {}
            for _ in range(12):
                for it in page.evaluate(JS_ITEMS):
                    items.setdefault(it["id"], it)
                if len(items) >= limit:
                    break
                page.mouse.wheel(0, 1200)
                page.wait_for_timeout(700)
            ctx.close()

    picked = list(items.values())[:limit]
    for it in picked:
        it["title"] = clean_title(it.get("text", ""))
        it["note"] = find_note(it["id"], it["title"])
    CACHE.write_text(json.dumps(picked, ensure_ascii=False, indent=2), encoding="utf-8")

    for it in picked:
        if it.get("cover"):
            dst = COVERS / f"{it['id']}.jpg"
            if not dst.exists() or dst.stat().st_size < 500:
                try:
                    req = urllib.request.Request(
                        it["cover"],
                        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.douyin.com/"},
                    )
                    with urllib.request.urlopen(req, timeout=15) as r:
                        dst.write_bytes(r.read())
                    it["cover_file"] = str(dst)
                except Exception as exc:
                    it["cover_error"] = f"{type(exc).__name__}"
            else:
                it["cover_file"] = str(dst)
    CACHE.write_text(json.dumps(picked, ensure_ascii=False, indent=2), encoding="utf-8")
    return picked


def clean_title(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^(热点\s+)?[\d.]+[万千]?\s+", "", t)
    t = re.sub(r"\s+", " ", t)
    return t[:110]


def load_cache() -> list[dict]:
    """读上次抓到的列表：启动时先把它显示出来，不用等浏览器。"""
    try:
        data = json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for it in data if isinstance(data, list) else []:
        cover = COVERS / f"{it.get('id')}.jpg"
        if cover.exists():
            it["cover_file"] = str(cover)
        out.append(it)
    return out


def scan_done() -> dict[str, str]:
    """扫一遍笔记目录，返回 {视频id: 笔记目录}。纯本地，不碰浏览器。"""
    root = _paths.NOTES_DIR
    out: dict[str, str] = {}
    if not root.exists():
        return out
    for d in root.iterdir():
        if not d.is_dir():
            continue
        src = d / "raw" / "source.json"
        if not src.exists():
            continue
        try:
            info = json.loads(src.read_text(encoding="utf-8"))
        except Exception:
            continue
        vid = str(info.get("id") or "").strip()
        if vid:
            out[vid] = str(d)
    return out


def find_note(vid: str, text: str = "") -> str:
    """已总结则返回笔记目录（按 raw/source.json 里的视频 id 匹配）。"""
    root = _paths.NOTES_DIR
    if not root.exists():
        return ""
    for d in root.iterdir():
        if not d.is_dir():
            continue
        src = d / "raw" / "source.json"
        if not src.exists():
            continue
        try:
            info = json.loads(src.read_text(encoding="utf-8"))
        except Exception:
            continue
        if str(info.get("id")) == str(vid):
            return str(d)
    return ""


if __name__ == "__main__":
    t0 = time.time()
    data = fetch(int(os.sys.argv[1]) if len(os.sys.argv) > 1 else 12)
    ok = sum(1 for d in data if d.get("cover_file"))
    print(f"{len(data)} items, {ok} covers, {time.time()-t0:.0f}s")
    for d in data[:6]:
        print(" ", d["id"], "|", (d["text"] or "")[:30], "|", d.get("duration"), "| cover:", bool(d.get("cover_file")))
