# -*- coding: utf-8 -*-
"""dyvid —— 下载/读取一条视频，抽口播 + 抽帧理解 + 生成带时间轴的 Markdown 笔记。

用法:
    python dyvid.py <抖音链接|本地文件> [--out DIR] [--max-frames N] [--api URL]

依赖:
    - 本机 ffmpeg/ffprobe
    - tools/pw-venv (playwright + faster-whisper)
    - 已登录的 dy-collect/profile
    - 本地 VLM 服务 (llama-server, OpenAI 兼容)
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import paths as _paths

TOOLS = _paths.TOOLS
WORK = _paths.WORK
CACHE = _paths.CACHE
PROFILE = _paths.PROFILE
OUT_ROOT = _paths.NOTES_DIR
LLAMA_DIR = _paths.LLAMA_DIR
MODEL = _paths.MODEL
MMPROJ = _paths.MMPROJ
API_DEFAULT = "http://127.0.0.1:8099/v1/chat/completions"

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", str(TOOLS / "hf-cache"))


SUMMARY_API = "http://127.0.0.1:8100/v1/chat/completions"


def _server_alive(api: str) -> bool:
    base = api.split("/v1/")[0]
    try:
        urllib.request.urlopen(base + "/health", timeout=2)
        return True
    except Exception:
        return False


def ensure_text_server(model: Path, ctx: int = 8192):
    """给「写笔记」单独起一个文本模型（和看画面的视觉模型分开）。"""
    base = SUMMARY_API.split("/v1/")[0]
    try:
        urllib.request.urlopen(base + "/health", timeout=2)
        return None
    except Exception:
        pass
    if not model.exists() or not _paths.LLAMA_SERVER.exists():
        return None
    proc = subprocess.Popen(
        [str(_paths.LLAMA_SERVER), "-m", str(model), "-ngl", "99", "--device", "Vulkan0",
         "--host", "127.0.0.1", "--port", "8100", "-c", str(ctx), "-np", "1"],
        cwd=str(_paths.LLAMA_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=0x08000000,
    )
    for _ in range(120):
        time.sleep(2)
        try:
            urllib.request.urlopen(base + "/health", timeout=2)
            return proc
        except Exception:
            continue
    return proc


def ensure_server(api: str, gpu_layers: int = 99, ctx: int = 8192, kv_q8: bool = False):
    """VLM 没起就拉起来，返回 Popen（我们自己起的才需要关）。"""
    base = api.split("/v1/")[0]
    try:
        urllib.request.urlopen(base + "/health", timeout=2)
        return None
    except Exception:
        pass
    if not (LLAMA_DIR / "llama-server.exe").exists() or not MODEL.exists():
        print("VLM 服务没起，而且找不到 llama-server 或模型文件。", flush=True)
        return None
    flags = 0x08000000  # CREATE_NO_WINDOW
    cmd = [str(LLAMA_DIR / "llama-server.exe"), "-m", str(MODEL), "--mmproj", str(MMPROJ),
           "-ngl", str(gpu_layers), "--device", "Vulkan0",
           "--host", "127.0.0.1", "--port", base.rsplit(":", 1)[-1],
           "-c", str(ctx), "-np", "1"]
    if kv_q8:
        cmd += ["--cache-type-k", "q8_0", "--cache-type-v", "q8_0"]
    proc = subprocess.Popen(
        cmd, cwd=str(LLAMA_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    for _ in range(120):
        time.sleep(2)
        try:
            urllib.request.urlopen(base + "/health", timeout=2)
            return proc
        except Exception:
            continue
    return proc
STOP_WORDS = ("内容由AI生成",)


def log(msg: str) -> None:
    print(msg, flush=True)


def run(cmd: list[str], timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


# ---------- 1. 取视频 ----------

def resolve_douyin(url: str) -> dict:
    from playwright.sync_api import sync_playwright

    media: list[str] = []

    def on_request(req):
        u = req.url
        if any(k in u for k in ("douyinvod", "video/tos", "/aweme/v1/play")):
            if u not in media:
                media.append(u)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="msedge", headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("request", on_request)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(6000)
        try:
            page.click("video", timeout=2500)
        except Exception:
            pass
        page.wait_for_timeout(2500)
        data = page.evaluate(
            """() => {
              const v = document.querySelector('video');
              const t = document.querySelector('h1');
              return {
                play: v ? (v.currentSrc || v.src) : '',
                sources: v ? Array.from(v.querySelectorAll('source')).map(s => s.src) : [],
                duration: v ? v.duration : 0,
                title: t ? t.innerText.trim() : document.title,
                url: location.href
              };
            }"""
        )
        ctx.close()
    data["media"] = media
    return data


def pick_media(data: dict) -> tuple[str, str]:
    urls = [c for c in ([data.get("play")] + list(data.get("sources") or []) + list(data.get("media") or []))
            if isinstance(c, str) and c.startswith("http")]
    video = next((u for u in urls if "media-video" in u), "")
    if not video:
        video = next((u for u in urls if "douyinvod" in u or "/video/tos" in u), "")
    if not video:
        video = urls[0] if urls else ""
    audio = next((u for u in urls if "media-audio" in u), "")
    return video, audio


def download(url: str, dst: Path) -> None:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
            "Referer": "https://www.douyin.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as r, open(dst, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)


# ---------- 2. 探测 ----------

def ffprobe(path: Path) -> dict:
    p = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)])
    return json.loads(p.stdout or "{}")


def probe_audio(path: Path, out_wav: Path, seconds: int = 60) -> dict:
    run(["ffmpeg", "-y", "-v", "error", "-t", str(seconds), "-i", str(path),
         "-ac", "1", "-ar", "16000", str(out_wav)])
    if not out_wav.exists() or out_wav.stat().st_size < 2000:
        return {"speech_ratio": 0.0, "chars_per_min": 0, "text": ""}

    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    from faster_whisper import WhisperModel

    model = WhisperModel("tiny", device="cpu", compute_type="int8", cpu_threads=max(2, (os.cpu_count() or 8) // 2))
    segments, _ = model.transcribe(str(out_wav), language="zh", vad_filter=True)
    segs = [s for s in segments]
    speech = sum(max(0.0, s.end - s.start) for s in segs)
    text = "".join(s.text for s in segs).strip()
    dur = max(1.0, min(seconds, float(ffprobe(path).get("format", {}).get("duration") or seconds)))
    chars_per_min = len(re.sub(r"\s", "", text)) * 60 / dur
    # 幻觉检测：短句高频重复
    repeats = len(segs) - len({s.text.strip()[:8] for s in segs}) if segs else 0
    return {
        "speech_ratio": round(speech / dur, 3),
        "chars_per_min": int(chars_per_min),
        "repeats": repeats,
        "text": text[:500],
    }


# ---------- 3. 抽帧 ----------

def scene_cuts(path: Path) -> list[float]:
    p = run(["ffmpeg", "-v", "info", "-i", str(path), "-filter:v", "select='gt(scene,0.35)',showinfo",
             "-f", "null", "-"], timeout=1800)
    return sorted({round(float(m), 2) for m in re.findall(r"pts_time:([\d.]+)", p.stderr)})


def pick_times(duration: float, cuts: list[float], mode: str, cap: int) -> list[float]:
    step = {"vision": 4.0, "sparse": 45.0, "dense": 60.0}.get(mode, 60.0)
    n = max(4, int(round(duration / step)))
    n = min(n, cap)
    uniform = [duration * i / max(1, n - 1) for i in range(n)] if n > 1 else [0.0]
    picked = sorted({round(t, 2) for t in (cuts + uniform) if 0 <= t < max(1.0, duration - 0.3)})
    if len(picked) > cap:
        idx = [round(i * (len(picked) - 1) / (cap - 1)) for i in range(cap)]
        picked = [picked[i] for i in sorted(set(idx))]
    return picked


def detect_crop(path: Path, seconds: int = 20) -> str | None:
    """用 ffmpeg cropdetect 对整条视频算一次裁边参数，返回 "w:h:x:y"。"""
    try:
        out = subprocess.run(
            ["ffmpeg", "-t", str(seconds), "-i", str(path),
             "-vf", "cropdetect=24:2:0", "-f", "null", "-"],
            capture_output=True, text=True, timeout=120,
        ).stderr
    except Exception:
        return None
    hits = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", out)
    if not hits:
        return None
    w, h, x, y = (int(v) for v in hits[-1])
    return f"{w}:{h}:{x}:{y}" if (w > 0 and h > 0) else None


def grab_frames(path: Path, times: list[float], out_dir: Path) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    crop = detect_crop(path)
    vf = ["-vf", f"crop={crop}"] if crop else []
    if crop:
        log(f"      裁黑边：{crop}")
    frames = []
    seen: set[str] = set()
    for t in times:
        name = f"{int(t)//60:02d}-{int(t)%60:02d}.png"
        if name in seen:
            continue
        seen.add(name)
        dst = out_dir / name
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), *vf,
             "-frames:v", "1", str(dst)])
        if dst.exists() and dst.stat().st_size > 1000:
            frames.append({"t": t, "file": str(dst)})
    return frames


# ---------- 4. 视觉理解 ----------

def short_title(text: str, n: int = 40) -> str:
    s = (text or "").strip().split("\n")[0]
    s = re.split(r"介绍：|[｜|]|#", s)[0].strip()
    m = re.match(r"(.+?[！!？?。])", s)
    return ((m.group(1) if m else s).strip())[:n] or "未命名"


def group_segments(segs: list[dict], max_chars: int = 90, max_gap: float = 1.5) -> list[dict]:
    out: list[dict] = []
    cur = None
    for s in segs:
        if cur and s["start"] - cur["end"] <= max_gap and len(cur["text"]) + len(s["text"]) <= max_chars:
            cur["text"] += s["text"]
            cur["end"] = s["end"]
        else:
            if cur:
                out.append(cur)
            cur = dict(s)
    if cur:
        out.append(cur)
    return out


def describe(frame: Path, when: str, context: str, ep: dict, title: str = "") -> str:
    b64 = base64.b64encode(frame.read_bytes()).decode()
    if context:
        q3 = "3. 画面和口播是否对得上（对不上就直说）"
    else:
        q3 = "3. 这一帧在整条视频里的作用（开场 / 演示某个操作 / 收尾）"
    prompt = (
        f"这是一个视频在 {when} 的画面。\n"
        f"视频标题/文案：{title[:120] or '（无）'}\n"
        f"同一时刻的口播内容：{context or '（无口播）'}\n\n"
        "请用中文回答三件事，每件一行，不要罗列无关的界面按钮：\n"
        "1. 画面在做什么（具体动作/操作/演示内容）\n"
        "2. 画面上出现的文字或关键信息（原样抄，最多 3 条）\n"
        f"{q3}\n"
        "硬性要求：只用你能直接看见的东西下判断。禁止写「似乎」「可能」「大概是」这类猜测词；"
        "看不清就写「看不清」。画面里的编号、页码、计数如果不明确，直接说不明确，不要猜它代表什么。"
    )
    payload = {
        "model": ep.get("model") or "qwen2.5-vl",
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            {"type": "text", "text": prompt},
        ]}],
        "max_tokens": 300,
        "temperature": 0.2,
    }
    headers = {"Content-Type": "application/json"}
    if ep.get("key"):
        headers["Authorization"] = f"Bearer {ep['key']}"
    req = urllib.request.Request(
        ep["url"], data=json.dumps(payload).encode(), headers=headers, method="POST",
    )
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                out = json.loads(r.read().decode("utf-8", "replace"))
            return out["choices"][0]["message"]["content"].strip()
        except Exception as exc:
            if attempt == 1:
                return f"（这一帧理解失败：{type(exc).__name__}）"
            time.sleep(2)
    return ""


def describe_grid(frames: list[dict], ep: dict, title: str) -> dict[str, str]:
    """把多帧拼成一张带时间戳的网格图，一次请求拿回每格描述（省时省 token）。"""
    from PIL import Image, ImageDraw, ImageFont

    cols = 3
    cw, ch = 640, 360
    rows = max(1, (len(frames) + cols - 1) // cols)
    sheet = Image.new("RGB", (cw * cols, ch * rows), (10, 12, 16))
    draw = ImageDraw.Draw(sheet)
    try:
        fnt = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 34)
    except Exception:
        fnt = ImageFont.load_default()

    for i, fr in enumerate(frames):
        try:
            im = Image.open(fr["file"]).convert("RGB")
        except Exception:
            continue
        im.thumbnail((cw, ch))
        ox = (i % cols) * cw + (cw - im.width) // 2
        oy = (i // cols) * ch + (ch - im.height) // 2
        sheet.paste(im, (ox, oy))
        cx, cy = (i % cols) * cw, (i // cols) * ch
        draw.rectangle([cx, cy, cx + 132, cy + 50], fill=(0, 0, 0))
        draw.text((cx + 8, cy + 5), mmss(fr["t"]), fill=(0, 240, 170), font=fnt)

    tmp = WORK / "_grid.jpg"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(tmp, quality=86)
    b64 = base64.b64encode(tmp.read_bytes()).decode()

    prompt = (
        f"这是同一条视频的 {len(frames)} 张截图拼成的网格图，按从左到右、从上到下排列，"
        "每格左上角标了该帧的时间点。\n"
        f"视频标题：{title[:100]}\n\n"
        "请按时间顺序逐格描述，一格一行，严格用竖线分三段：\n"
        "时间|这一格在干什么（具体动作/演示内容）|画面上的关键文字（原样抄，没有写「无」）\n\n"
        "要求：只写看得见的；数字、编号不明确就直说，不要猜；每格不超过 60 字。\n"
        "禁止写「展示操作界面」「在演示」「画面中的人」这类空话——要说清是哪个界面、在点什么、屏幕上最显眼的字是什么。\n"
        "不要写总结和评价。"
    )
    payload = {
        "model": ep.get("model") or "qwen2.5-vl",
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            {"type": "text", "text": prompt},
        ]}],
        "max_tokens": 900,
        "temperature": 0.2,
    }
    headers = {"Content-Type": "application/json"}
    if ep.get("key"):
        headers["Authorization"] = f"Bearer {ep['key']}"
    req = urllib.request.Request(
        ep["url"], data=json.dumps(payload).encode(), headers=headers, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            out = json.loads(r.read().decode("utf-8", "replace"))
        text = out["choices"][0]["message"]["content"].strip()
        (WORK / "_grid_raw.txt").write_text(text, encoding="utf-8")
    except Exception as exc:
        return {mmss(f["t"]): f"（看图失败：{type(exc).__name__} {str(exc)[:60]}）" for f in frames}

    got: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip().lstrip("-• ").strip()
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 2:
            continue
        when = parts[0].strip(" []")
        body = parts[1]
        if len(parts) > 2 and parts[2] and parts[2] not in ("无", "（无）"):
            body += f"（画面文字：{parts[2]}）"
        got[when] = body
    # 时间对不上时按顺序兜底
    fallback = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for i, f in enumerate(frames):
        key = mmss(f["t"])
        if key not in got:
            got[key] = fallback[i] if i < len(fallback) else ""
    return got


# ---------- 5. 合成 ----------

def mmss(t: float) -> str:
    return f"{int(t)//60:02d}:{int(t)%60:02d}"


def _chat(ep: dict, prompt: str, max_tokens: int = 700) -> str:
    headers = {"Content-Type": "application/json"}
    if ep.get("key"):
        headers["Authorization"] = f"Bearer {ep['key']}"
    payload = {
        "model": ep.get("model") or "qwen2.5-vl",
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}]}],
        "max_tokens": max_tokens,
        "temperature": 0.3,
    }
    req = urllib.request.Request(
        ep["url"], data=json.dumps(payload).encode(), headers=headers, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            out = json.loads(r.read().decode("utf-8", "replace"))
        return out["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        return f"（总结调用失败：{type(exc).__name__} {detail}）"


CFG_PATH = _paths.CONFIG_PATH


def load_config() -> dict:
    try:
        return json.loads(CFG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _read_key(filename: str, fallback: Path) -> str:
    key = (os.environ.get("DYVID_API_KEY") or "").strip()
    if key:
        return key
    p = Path(filename) if filename else fallback
    if not p.is_absolute():
        p = _paths.REPO / p
    try:
        return p.read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def vision_endpoint(cfg: dict, default_api: str) -> dict:
    """看画面用哪个模型：配置成 api（云端多模态）就走那边，否则用本地 llama.cpp。"""
    v = cfg.get("vision") or {}
    if v.get("mode") == "api" and v.get("api_base"):
        return {
            "url": v["api_base"],
            "model": v.get("api_model", ""),
            "key": _read_key(v.get("api_key_file") or "", _paths.VISION_KEY_FILE),
        }
    return {"url": default_api, "model": "qwen2.5-vl", "key": ""}


def summary_endpoint(cfg: dict, default_api: str) -> dict:
    """总结用哪个模型：配置成 api 就走云端，否则用本地端点。"""
    s = cfg.get("summary") or {}
    if s.get("mode") == "api" and s.get("api_base"):
        key = (os.environ.get("DYVID_API_KEY") or "").strip()
        if not key:
            kf = s.get("api_key_file") or ""
            p = Path(kf) if kf else _paths.API_KEY_FILE
            if not p.is_absolute():
                p = _paths.REPO / p
            try:
                key = p.read_text(encoding="utf-8").strip()
            except Exception:
                key = ""
        return {"url": s["api_base"], "model": s.get("api_model", ""), "key": key}
    return {"url": default_api, "model": "qwen2.5-vl", "key": ""}


STYLES = {
    "深度解析": "像给同行讲解：讲清作者的判断依据、适用边界和取舍，指出他没说的地方。",
    "教程": "像操作手册：把步骤写成可执行清单，保留工具名、参数、快捷键，每步说清目的。",
    "精简": "只留结论和关键动作，去掉铺垫和情绪，总长控制在 300 字内。",
    "会议纪要": "按主题分段，每条写「说了什么 → 结论/待办」，不评价好坏。",
}

REWRITE = (
    "下面是一份视频拆解草稿。请重写一版，仍然保持「总述 / 大纲 / 核心要点 / 金句 / 适合」五段：\n"
    "1. 总述压到 2~3 句，把用到的关键工具或名词点名，不要空泛概括；\n"
    "2. 大纲每章说明 20~50 字，只讲这一章在说什么，时间戳原样保留，不许改不许编；\n"
    "3. 核心要点每条都要有具体信息（工具名、数字、参数、顺序），删掉空话；\n"
    "4. 金句必须是口播原话，不要润色；\n"
    "5. 大纲里已有的 *Screenshot-[mm:ss] 标记必须原样保留，不要删、不要移动位置；\n"
    "6. 不要新增段落、不要写开场白。\n\n"
    "草稿：\n{draft}"
)


def parse_chapters(text: str) -> dict:
    """解析「总述 + 大纲 + 要点 + 金句 + 适合谁」结构。"""
    out = {"overview": "", "chapters": [], "points": [], "quotes": [],
           "audience": "", "notes": []}
    mode = "overview"
    for raw in (text or "").splitlines():
        ln = raw.strip()
        if not ln:
            continue
        if ln.startswith("总述"):
            out["overview"] = re.sub(r"^总述[：:]\s*", "", ln)
            mode = "overview"
            continue
        if re.match(r"^(大纲|章节|结构分段)\s*[：:]?$", ln) or ln.startswith("### 大纲"):
            mode = "chapters"
            continue
        if re.match(r"^(核心要点|要点|关键信息)\s*[：:]?$", ln) or ln.startswith("### 核心要点"):
            mode = "points"
            continue
        if re.match(r"^(金句|原话)\s*[：:]?$", ln) or ln.startswith("### 金句"):
            mode = "quotes"
            continue
        if re.match(r"^(适合|受众|适合谁看)", ln) or ln.startswith("### 适合"):
            out["audience"] = re.sub(r"^(适合谁看|适合|受众)\s*[：:]\s*", "", ln)
            continue
        if re.match(r"^(注意|备注)", ln):
            out["notes"].append(re.sub(r"^(注意|备注)[：:]\s*", "", ln))
            continue

        m = re.match(r"^(?:[-*]\s*)?\[?(\d{1,2}:\d{2})\]?\s*[｜|]\s*([^｜|]+)[｜|]?\s*(.*)$", ln)
        if m and mode in ("overview", "chapters"):
            out["chapters"].append({"t": m.group(1), "title": m.group(2).strip(),
                                    "desc": m.group(3).strip()})
            mode = "chapters"
            continue
        body = re.sub(r"^[-*]\s*", "", ln)
        if mode == "points":
            out["points"].append(body)
        elif mode == "quotes":
            out["quotes"].append(body)
        elif not out["overview"]:
            out["overview"] = body
        elif out["chapters"]:
            out["chapters"][-1]["desc"] = (out["chapters"][-1]["desc"] + " " + body).strip()

    for ch in out["chapters"]:
        mm = re.search(r"[（(]?\s*(?:注意|注)[：:]\s*(.+?)[）)]?$", ch["desc"])
        if mm:
            out["notes"].append(mm.group(1).strip())
            ch["desc"] = ch["desc"][:mm.start()].strip(" ，。,;；")
        # 模型标的「这里该配图」时间点
        sm = re.search(r"\*?\s*Screenshot\s*-\s*\[?(\d{1,2}:\d{2})\]?", ch["desc"])
        if sm:
            ch["shot"] = sm.group(1)
            ch["desc"] = (ch["desc"][:sm.start()] + ch["desc"][sm.end():]).strip(" ，。,;；")
    return out


def summarize(meta: dict, segs: list[dict], frames: list[dict], ep: dict,
              style: str = "深度解析", extra: str = "") -> dict:
    """带时间戳的口播 + 画面记录 → 抖音式「章节要点」→ 再重写一遍。"""
    transcript = "\n".join(f"[{mmss(s['start'])}] {s['text']}" for s in segs).strip()
    frames_txt = "\n".join(
        f"第{mmss(f['t'])}：{(f.get('desc') or '').replace(chr(10), ' ')}" for f in frames
    )
    style_txt = STYLES.get(style, STYLES["深度解析"])
    prompt = (
        "你在给一条抖音视频做结构化的内容拆解，用于存进个人知识库。\n"
        "要让人不看视频就知道：这条讲了什么、按什么顺序讲、核心结论是什么、哪句是原话。\n\n"
        f"标题：{meta.get('title', '')}\n时长：{mmss(meta.get('duration', 0))}\n"
        f"偏向：{style_txt}\n"
        + (f"用户额外要求：{extra}\n" if extra.strip() else "")
        + "\n口播（方括号是时间点）：\n" + (transcript or "（这条视频没有口播）") + "\n\n"
        f"画面记录：\n{frames_txt}\n\n"
        "严格按下面五段输出，段名照抄，不要写别的：\n\n"
        "总述：2~3 句。先说这条视频解决什么问题，再把其中的关键工具/名词按顺序串一遍。\n\n"
        "大纲：\n"
        "00:00｜引言｜\n"
        "00:07｜DSH Market｜这一章的一句话说明，20~50 字，只讲这一章在说什么\n"
        "00:38｜Better Sidebar｜……\n\n"
        "核心要点：\n"
        "- 3~5 条，每条一句，是这个视频最该被记住的结论或做法，要具体到工具名/数字/参数\n"
        "- 不要写「要注意」「很重要」这种没有信息量的句子\n\n"
        "金句：\n"
        "- 1~2 条，从口播里原样摘录，不改写、不概括，后面标上 [mm:ss]\n\n"
        "适合：一句话，说清什么人适合看这条（例如「刚装完 DSH、还没配插件的人」）。\n\n"
        "规则：\n"
        "1. 大纲按时间顺序，4~8 章，标题不超过 10 个字；\n"
        "2. 时间只能取自上面口播里的方括号，不许自己编；找不到就跳过这一章；\n"
        "3. 开场用「引言」、结尾用「结语」，这两章说明可以留空；\n"
        "4. 金句必须是口播里真实出现的原话，宁可少写也不要编；\n"
        "5. 口播里的口头禅、「家人们」「点赞关注」「我是XX」这类引流话术、与内容无关的寒暄，"
        "一律不要写进任何一段；\n"
        "6. 专有名词、工具名、品牌名保留原文英文（如 Better Sidebar、MemSearch），不要翻译成中文；\n"
        "7. 如果发现口播和画面矛盾、或明显没讲清，在最后单独加一行：注意：<一句话>。没有就不加。"
    )
    draft = _chat(ep, prompt, 1200)
    empty = {"overview": draft, "chapters": [], "points": [], "quotes": [],
             "audience": "", "notes": []}
    if not draft or draft.startswith("（"):
        return empty
    parsed = parse_chapters(draft)
    if not parsed["chapters"]:
        return parsed
    polished = _chat(ep, REWRITE.format(draft=draft), 1200)
    better = parse_chapters(polished) if polished and not polished.startswith("（") else None
    if better and better["chapters"] and better["overview"]:
        return better
    return parsed


def render(meta: dict, probe: dict, segs: list[dict], frames: list[dict], conclusion: dict, out_dir: Path) -> Path:
    lines = [f"# {meta['title']}", ""]
    lines.append(f"- 原始链接：{meta.get('url') or '本地文件'}")
    lines.append(f"- 时长：{mmss(meta['duration'])}")
    lines.append(f"- 处理方式：{meta['mode_label']}")
    if probe.get("chars_per_min") is not None:
        lines.append(f"- 口播强度：{probe.get('chars_per_min', 0)} 字/分钟，语音占比 {probe.get('speech_ratio', 0):.0%}")
    lines.append("")

    concl = conclusion or {}
    lines += ["## 章节要点", "", concl.get("overview") or "（未生成）", ""]
    if concl.get("chapters"):
        lines += ["### 大纲", ""]
        for ch in concl["chapters"]:
            row = f"- **{ch['t']}** {ch['title']}"
            if ch.get("desc"):
                row += f" —— {ch['desc']}"
            lines.append(row)
        lines.append("")
    if concl.get("points"):
        lines += ["### 核心要点", ""] + [f"- {p}" for p in concl["points"]] + [""]
    if concl.get("quotes"):
        lines += ["### 金句", ""] + [f"> {q}" for q in concl["quotes"]] + [""]
    if concl.get("audience"):
        lines += ["### 适合谁看", "", concl["audience"], ""]
    if concl.get("notes"):
        lines += ["> 注意：" + "；".join(concl["notes"]), ""]
    if frames:
        lines += ["## 时间轴", "", "| 时间 | 口播 | 画面 |", "| --- | --- | --- |"]
        for f in frames:
            if Path(f["file"]).name.startswith("ch_"):  # 章节配图不占时间轴
                continue
            ctx = next((s["text"] for s in segs if s["start"] <= f["t"] <= s["end"] + 3), "")
            ctx = ctx.replace("\n", " ").replace("|", "／")[:80]
            first = (f.get("desc", "").split("\n")[0] or "").lstrip("1. ").replace("|", "／")
            lines.append(f"| {mmss(f['t'])} | {ctx or '（无）'} | {first[:90]} |")
        lines.append("")

    if segs:
        lines += ["## 口播整理", ""]
        for s in group_segments(segs):
            lines.append(f"- **{mmss(s['start'])}–{mmss(s['end'])}** {s['text']}")
        lines.append("")

    if frames:
        lines += ["## 关键画面", ""]
        for f in frames:
            name = Path(f["file"]).name
            if not f.get("desc") and not name.startswith("ch_"):
                continue
            body = [ln.strip() for ln in (f.get("desc") or "").splitlines() if ln.strip()]
            lines += [f"### {mmss(f['t'])}", "", f"![{mmss(f['t'])}](frames/{name})", ""]
            lines += body + [""]

    md = out_dir / "笔记.md"
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("\n".join(lines), encoding="utf-8")
    return md


def load_run(video_id: str, max_frames: int) -> dict | None:
    """有缓存就直接用：跳过下载、转写、看图，只重跑总结。"""
    if not video_id:
        return None
    d = CACHE / video_id
    try:
        data = json.loads((d / "run.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    if data.get("max_frames") != max_frames:
        return None
    frames = data.get("frames") or []
    for f in frames:
        p = d / "frames" / f["file"]
        if not p.exists():
            return None
        f["file"] = str(p)
    if not frames:
        return None
    video = d / "video.mp4"
    return {"meta": data["meta"], "probe": data["probe"], "segs": data["segs"],
            "frames": frames, "video": str(video) if video.exists() else None}


def save_run(video_id: str, max_frames: int, meta: dict, probe: dict,
             segs: list[dict], frames: list[dict], video: Path | None = None) -> None:
    if not video_id or not frames:
        return
    d = CACHE / video_id
    (d / "frames").mkdir(parents=True, exist_ok=True)
    stored = []
    for f in frames:
        name = Path(f["file"]).name
        dst = d / "frames" / name
        if not dst.exists():
            dst.write_bytes(Path(f["file"]).read_bytes())
        stored.append({"t": f["t"], "file": name, "desc": f.get("desc", "")})
    if video and Path(video).exists():
        try:
            dst_v = d / "video.mp4"
            if not dst_v.exists():
                dst_v.write_bytes(Path(video).read_bytes())
        except Exception:
            pass
    (d / "run.json").write_text(json.dumps(
        {"max_frames": max_frames, "meta": meta, "probe": probe, "segs": segs, "frames": stored},
        ensure_ascii=False), encoding="utf-8")


def parse_official(text: str) -> dict:
    """把抖音官方「章节要点」的纯文本解析成总述 + 章节。"""
    out = {"overview": "", "chapters": []}
    lines = [ln.strip() for ln in (text or "").splitlines()]
    i = 0
    # 开头几行（去掉标题「章节要点」）是总述
    overview = []
    while i < len(lines):
        ln = lines[i]
        if re.fullmatch(r"\d{1,2}:\d{2}", ln):
            break
        if ln and ln != "章节要点":
            overview.append(ln)
        i += 1
    out["overview"] = " ".join(overview).strip()
    while i < len(lines):
        ln = lines[i]
        m = re.fullmatch(r"(\d{1,2}:\d{2})", ln)
        if not m:
            i += 1
            continue
        t = m.group(1)
        i += 1
        title = ""
        desc = []
        while i < len(lines) and not re.fullmatch(r"\d{1,2}:\d{2}", lines[i]):
            s = lines[i]
            i += 1
            if not s:
                continue
            if not title:
                title = s
            else:
                desc.append(s)
        out["chapters"].append({"t": t, "title": title, "desc": " ".join(desc).strip()})
    return out


def fetch_official(target: str) -> dict | None:
    """读抖音页面里自带的 AI 章节要点（30 秒内，不用下载、不用转写）。"""
    try:
        import pwlock
        from playwright.sync_api import sync_playwright
    except Exception:
        return None
    try:
        with pwlock.LOCK:
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(
                    str(PROFILE), channel="msedge", headless=True,
                    viewport={"width": 1440, "height": 1000},
                    args=["--disable-blink-features=AutomationControlled"])
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(target, wait_until="domcontentloaded")
                page.wait_for_timeout(5000)
                data = page.evaluate(OFFICIAL_JS)
                ctx.close()
    except Exception as exc:
        log(f"      读官方要点失败：{type(exc).__name__}")
        return None
    parsed = parse_official(data.get("text", ""))
    if not parsed["chapters"]:
        return None
    parsed["title"] = data.get("title") or ""
    parsed["duration"] = float(data.get("duration") or 0)
    return parsed


def summarize_from_chapters(meta: dict, official: dict, ep: dict,
                            style: str = "深度解析", extra: str = "") -> dict:
    """拿官方章节要点当骨架，补出我们自己的五段。"""
    outline = "\n".join(
        f"{c['t']}｜{c['title']}｜{c['desc']}" for c in official.get("chapters", [])
    )
    prompt = (
        "下面是抖音给这条视频自动生成的「章节要点」。以它为骨架，写一份更实看的内容拆解。\n"
        "注意：你手上只有这份要点，没有原始口播，所以不要编造细节，也不要硬凑金句。\n\n"
        f"标题：{meta.get('title', '')}\n\n"
        f"官方总述：{official.get('overview', '')}\n\n"
        f"官方章节：\n{outline}\n\n"
        f"偏向：{STYLES.get(style, STYLES['深度解析'])}\n"
        + (f"用户额外要求：{extra}\n" if extra.strip() else "")
        + "\n严格按下面五段输出，段名照抄：\n"
        "总述：2~3 句，比官方那段更利落，点出这条视频真正解决什么问题。\n"
        "大纲：\n"
        "00:00｜引言｜\n"
        "00:07｜章节名｜一句话说明（20~50 字）\n"
        "核心要点：\n"
        "- 3~5 条，每条一句，从官方内容里提炼，保留工具名和数字\n"
        "金句：\n"
        "- 如果官方内容里有值得直接引用的原话就抄 1~2 条；没有就写「无」\n"
        "适合：一句话，谁该看这条\n"
        "规则：时间戳必须沿用官方给的时间，不许改、不许编；章节标题不超过 10 个字。"
    )
    text = _chat(ep, prompt, 1200)
    parsed = parse_chapters(text) if text and not text.startswith("（") else {}
    if parsed.get("chapters"):
        parsed["quotes"] = [q for q in parsed.get("quotes", []) if q not in ("无", "（无）")]
        return parsed
    # 兜底：直接用官方内容
    return {"overview": official.get("overview", ""),
            "chapters": official.get("chapters", []),
            "points": [], "quotes": [], "audience": "", "notes": []}


def cache_video(target: str, video_id: str) -> Path | None:
    """缓存命中但缺视频时，只把视频下载下来（为了按章节截帧）。"""
    d = CACHE / video_id
    dst = d / "video.mp4"
    if dst.exists() and dst.stat().st_size > 10000:
        return dst
    try:
        data = resolve_douyin(target)
        vurl, aurl = pick_media(data)
        if not vurl:
            return None
        d.mkdir(parents=True, exist_ok=True)
        tmpv = WORK / f"lazy_{video_id}.mp4"
        download(vurl, tmpv)
        if aurl:
            tmpa = WORK / f"lazy_{video_id}.m4a"
            download(aurl, tmpa)
            run(["ffmpeg", "-y", "-v", "error", "-i", str(tmpv), "-i", str(tmpa),
                 "-c", "copy", str(dst)])
            for p in (tmpv, tmpa):
                p.unlink(missing_ok=True)
            if not dst.exists():
                dst.write_bytes(tmpv.read_bytes()) if tmpv.exists() else None
        else:
            tmpv.replace(dst)
        return dst if dst.exists() else None
    except Exception as exc:
        log(f"      下视频失败（跳过章节配图）：{type(exc).__name__}")
        return None


def find_note_dir(video_id: str) -> Path | None:
    """同一条视频重做时复用原来的笔记目录，不要一天生成一个。"""
    if not video_id:
        return None
    try:
        for d in OUT_ROOT.iterdir():
            src = d / "raw" / "source.json"
            if not src.exists():
                continue
            try:
                info = json.loads(src.read_text(encoding="utf-8"))
            except Exception:
                continue
            if str(info.get("id")) == str(video_id):
                return d
    except Exception:
        pass
    return None


def finish(args, meta: dict, probe: dict, segs: list[dict], frames: list[dict],
           started: float, server, video: Path | None = None,
           conclusion: dict | None = None) -> int:
    """总结 → 写笔记 → 落盘。缓存命中、快速版、正常流程都走这里。"""
    log(f"[5/5] 写笔记…（已用 {time.time()-started:.0f}s）")
    ep = summary_endpoint(load_config(), args.api)
    if ep["url"] != args.api:
        host = ep["url"].split("/")[2] if "//" in ep["url"] else ep["url"]
        log(f"      总结走 API：{ep['model']} @ {host}")
        if not ep["key"]:
            log("      ⚠ 没读到 API key（api_key.txt 或 DYVID_API_KEY）")
    else:
        # 本地写笔记：配了独立文本模型就用它，没配就退回视觉模型
        text_model = _paths.SUMMARY_MODEL
        text_proc = None
        if text_model.exists():
            log(f"      本地文本模型：{text_model.name}")
            text_proc = ensure_text_server(text_model)
            if text_proc is not None or _server_alive(SUMMARY_API):
                ep = {"url": SUMMARY_API, "model": "local", "key": ""}
        if ep["url"] == args.api:
            log("      没有配置文本模型，用本地视觉模型 7B 做总结")
            if server is None:
                server = ensure_server(args.api, gpu_layers=args.ngl if args.ngl is not None else 99,
                                       ctx=8192, kv_q8=False)
    if conclusion is None:
        conclusion = summarize(meta, segs, frames, ep, style=args.style, extra=args.extra)

    existing = find_note_dir(str(meta.get("id") or ""))
    if existing is not None:
        out_dir = existing
        log(f"      沿用已有笔记目录：{existing.name}")
    else:
        slug = re.sub(r'[\\/:*?"<>|\n\r\t]', "", meta["title"]).strip()
        slug = re.sub(r"\s+", " ", slug)[:36].strip().rstrip(". ") or "video"
        out_dir = Path(args.out) if args.out else OUT_ROOT / f"{datetime.now():%Y-%m-%d}_{slug}"
    out_dir.mkdir(parents=True, exist_ok=True)
    frames_out = out_dir / "frames"
    frames_out.mkdir(parents=True, exist_ok=True)
    for f in frames:
        src = Path(f["file"])
        dst = frames_out / src.name
        dst.write_bytes(src.read_bytes())
        f["file"] = str(dst)

    md = render(meta, probe, segs, frames, conclusion, out_dir)
    (out_dir / "raw").mkdir(exist_ok=True)
    (out_dir / "raw" / "source.json").write_text(
        json.dumps({"id": meta.get("id", ""), "url": meta.get("url"), "title": meta.get("title")},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "raw" / "probe.json").write_text(json.dumps(probe, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "raw" / "transcript.json").write_text(json.dumps(segs, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "raw" / "frames.json").write_text(json.dumps(frames, ensure_ascii=False, indent=2), encoding="utf-8")

    log(f"完成，用时 {time.time()-started:.0f}s")
    log(str(md))
    for p in WORK.glob("src_*"):
        try:
            p.unlink()
        except Exception:
            pass
    if server:
        server.terminate()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", help="抖音链接或本地视频文件")
    ap.add_argument("--out", default=None)
    ap.add_argument("--max-frames", type=int, default=24)
    ap.add_argument("--api", default=API_DEFAULT)
    ap.add_argument("--low-vram", action="store_true", help="少占显存：部分层放内存、上下文减半")
    ap.add_argument("--ngl", type=int, default=None, help="放到 GPU 的层数：99=全 GPU，20=低占用，0=全内存")
    ap.add_argument("--style", default="深度解析", choices=list(STYLES), help="笔记风格")
    ap.add_argument("--extra", default="", help="额外的写作要求")
    ap.add_argument("--full", action="store_true", help="跳过快速版，强制完整流程")
    args = ap.parse_args()

    WORK.mkdir(parents=True, exist_ok=True)
    started = time.time()
    m_id = re.search(r"/video/(\d+)", args.target or "")
    cached = load_run(m_id.group(1) if m_id else "", args.max_frames)
    if cached:
        log(f"命中缓存：跳过下载 / 转写 / 看图（{len(cached['frames'])} 帧、{len(cached['segs'])} 段）")
        video = cached.get("video")
        if not video and m_id:
            log("      缓存里没有视频，补下一份（章节配图用）…")
            video = cache_video(args.target, m_id.group(1))
        return finish(args, cached["meta"], cached["probe"], cached["segs"],
                      cached["frames"], started, None, video)

    # 快速版：抖音页面自带 AI「章节要点」，有就直接用，不下载不转写
    if m_id and not args.full:
        official = fetch_official(args.target)
        if official and official.get("chapters"):
            log(f"命中抖音官方章节要点（{len(official['chapters'])} 章），跳过下载 / 转写 / 看图")
            meta = {
                "title": short_title(official.get("title") or "未命名"),
                "url": args.target,
                "id": m_id.group(1),
                "duration": official.get("duration") or 0,
                "mode_label": "抖音官方章节要点（快速版）",
            }
            ep = summary_endpoint(load_config(), args.api)
            conclusion = summarize_from_chapters(meta, official, ep, args.style, args.extra)
            return finish(args, meta, {"chars_per_min": None}, [], [], started, None, None, conclusion)
        log("      这条没有官方章节要点，走完整流程")
    gpu_layers = args.ngl if args.ngl is not None else (20 if args.low_vram else 99)
    _vep = vision_endpoint(load_config(), args.api)
    server = None
    if _vep["url"] == args.api:  # 只有看画面走本地模型时才起 llama-server
        server = ensure_server(
            args.api,
            gpu_layers=gpu_layers,
            ctx=4096 if args.low_vram else 8192,
            kv_q8=args.low_vram,
        )
    else:
        log(f"      看画面走云端 API，本地模型不启动")

    if Path(args.target).exists():
        video = Path(args.target)
        info = {"title": video.stem, "duration": 0.0, "url": None}
        probe_info = ffprobe(video)
        info["duration"] = float(probe_info.get("format", {}).get("duration") or 0)
        meta = {"title": info["title"], "duration": info["duration"], "url": None}
    else:
        log("[1/5] 解析页面…")
        data = resolve_douyin(args.target)
        vurl, aurl = pick_media(data)
        if not vurl:
            log("取不到可下载的播放地址（可能登录态过期，或该视频不支持）。")
            return 2
        info = {"title": data.get("title") or "未命名", "duration": float(data.get("duration") or 0), "url": args.target}
        m_id = re.search(r"/video/(\d+)", (data.get("url") or "") + " " + args.target)
        aweme_id = m_id.group(1) if m_id else ""
        base = WORK / f"src_{int(time.time())}"
        log("[1/5] 下载视频…")
        download(vurl, base.with_suffix(".video.mp4"))
        if aurl:
            log("      下载音轨…")
            download(aurl, base.with_suffix(".audio.m4a"))
            video = base.with_suffix(".mp4")
            mux = run(["ffmpeg", "-y", "-v", "error",
                       "-i", str(base.with_suffix(".video.mp4")),
                       "-i", str(base.with_suffix(".audio.m4a")),
                       "-c", "copy", str(video)])
            if not video.exists() or mux.returncode != 0:
                log("      合并失败，只用画面轨")
                video = base.with_suffix(".video.mp4")
        else:
            video = base.with_suffix(".video.mp4")
        pb = ffprobe(video)
        meta = {
            "title": short_title(info["title"]),
            "desc": info["title"],
            "duration": float(pb.get("format", {}).get("duration") or info["duration"]),
            "url": args.target,
            "id": aweme_id,
        }

    meta["duration"] = meta["duration"] or 60.0

    log(f"[2/5] 探测口播…（已用 {time.time()-started:.0f}s）")
    has_audio = any(s.get("codec_type") == "audio" for s in ffprobe(video).get("streams", []))
    probe = {"speech_ratio": 0.0, "chars_per_min": 0}
    if has_audio:
        probe = probe_audio(video, WORK / "probe.wav")

    if not has_audio:
        mode = "vision"
        meta["mode_label"] = "无音轨，纯画面理解"
    elif probe.get("chars_per_min", 0) < 60 or probe.get("speech_ratio", 0) < 0.15:
        mode = "vision"
        meta["mode_label"] = f"基本无口播（{probe.get('chars_per_min', 0)} 字/分钟），纯画面理解"
    elif probe.get("chars_per_min", 0) < 200:
        mode = "sparse"
        meta["mode_label"] = f"稀疏口播（{probe.get('chars_per_min', 0)} 字/分钟）"
    else:
        mode = "dense"
        meta["mode_label"] = f"口播为主（{probe.get('chars_per_min', 0)} 字/分钟）"
    log(f"      判定：{meta['mode_label']}")

    log(f"[3/5] 抽帧…（已用 {time.time()-started:.0f}s）")
    cuts = scene_cuts(video)
    times = pick_times(meta["duration"], cuts, mode, args.max_frames)
    log(f"      场景切点 {len(cuts)} 个，取 {len(times)} 帧")

    segs: list[dict] = []
    if mode in ("dense", "sparse"):
        log("[3/5] 全量转写…")
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        from faster_whisper import WhisperModel

        model = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=max(2, (os.cpu_count() or 8) // 2))
        raw, _ = model.transcribe(
            str(video), language="zh", vad_filter=True,
            initial_prompt=(meta["title"] + "。" + (meta.get("desc") or ""))[:180] or None,
        )
        segs = [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in raw if s.text.strip()]
        log(f"      {len(segs)} 段")

    log(f"[4/5] 逐帧理解…（已用 {time.time()-started:.0f}s）")
    vep = vision_endpoint(load_config(), args.api)
    if vep["url"] != args.api:
        log(f"      看画面走 API：{vep['model'] or '（未填模型名）'}")
    frames_dir = WORK / "frames"
    frames = grab_frames(video, times, frames_dir)
    if frames:
        if len(frames) <= 8:
            # 帧少时逐帧问，描述明显更准（7B 在多格拼图上会偷懒）
            log(f"      逐帧理解 {len(frames)} 帧")
            for i, f in enumerate(frames, 1):
                ctx = next((s["text"] for s in segs if s["start"] <= f["t"] <= s["end"] + 3), "")
                f["desc"] = describe(Path(f["file"]), mmss(f["t"]), ctx, vep, meta["title"])
                log(f"      {i}/{len(frames)} @{mmss(f['t'])}")
        else:
            # 帧多时拼成一张网格图，一次看完，省时间
            log(f"      帧多，拼成网格图一次看完（{len(frames)} 格）")
            descs = describe_grid(frames, vep, meta["title"])
            for f in frames:
                f["desc"] = descs.get(mmss(f["t"]), "")
            log(f"      {sum(1 for f in frames if f.get('desc'))}/{len(frames)} 格有描述")

    save_run(meta.get("id", ""), args.max_frames, meta, probe, segs, frames, video)
    return finish(args, meta, probe, segs, frames, started, server, video)


if __name__ == "__main__":
    sys.exit(main())
