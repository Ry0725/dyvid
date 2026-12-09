# -*- coding: utf-8 -*-
"""本地模型清单与下载。

两类：
- 视频模型（多模态）：看画面用，权重 + mmproj 两个文件
- 文本模型：写笔记用，单文件

都从 hf-mirror 拉（国内直连 HuggingFace 基本不通），下到 data/models/。
"""
from __future__ import annotations

import threading
import time
import urllib.request
from pathlib import Path

import paths as _paths

MIRROR = "https://hf-mirror.com/{repo}/resolve/main/{name}"

VISION = [
    {
        "key": "vl3b",
        "name": "Qwen2.5-VL 3B",
        "params": "3B · Q4_K_M",
        "size": "约 3 GB",
        "need": "4G 显存 / 8G 内存",
        "pros": "快、省显存；复杂界面和长文字会漏",
        "repo": "ggml-org/Qwen2.5-VL-3B-Instruct-GGUF",
        "model": "Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf",
        "mmproj": "mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf",
    },
    {
        "key": "vl7b",
        "name": "Qwen2.5-VL 7B",
        "params": "7B · Q4_K_M",
        "size": "约 5 GB",
        "need": "8G 显存 / 16G 内存",
        "pros": "描述准、中文界面文字识别好，性价比最高（推荐）",
        "repo": "ggml-org/Qwen2.5-VL-7B-Instruct-GGUF",
        "model": "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
        "mmproj": "mmproj-Qwen2.5-VL-7B-Instruct-Q8_0.gguf",
    },
    {
        "key": "vl7bq8",
        "name": "Qwen2.5-VL 7B",
        "params": "7B · Q8_0",
        "size": "约 9 GB",
        "need": "12G 显存 / 16G 内存",
        "pros": "画质损失最小，小字和图表更清楚",
        "repo": "ggml-org/Qwen2.5-VL-7B-Instruct-GGUF",
        "model": "Qwen2.5-VL-7B-Instruct-Q8_0.gguf",
        "mmproj": "mmproj-Qwen2.5-VL-7B-Instruct-Q8_0.gguf",
    },
    {
        "key": "vl32b",
        "name": "Qwen2.5-VL 32B",
        "params": "32B · Q4_K_M",
        "size": "约 19 GB",
        "need": "24G 显存 / 32G 内存",
        "pros": "最强的画面理解，复杂操作演示、代码界面也读得懂",
        "repo": "ggml-org/Qwen2.5-VL-32B-Instruct-GGUF",
        "model": "Qwen2.5-VL-32B-Instruct-Q4_K_M.gguf",
        "mmproj": "mmproj-Qwen2.5-VL-32B-Instruct-Q8_0.gguf",
    },
]

TEXT = [
    {
        "key": "q3_4b",
        "name": "Qwen3 4B",
        "params": "4B · Q4_K_M",
        "size": "约 2.5 GB",
        "need": "4G 显存 / 8G 内存",
        "pros": "能跑就行，写出来的东西比较平",
        "repo": "Qwen/Qwen3-4B-GGUF",
        "model": "Qwen3-4B-Q4_K_M.gguf",
    },
    {
        "key": "q3_8b",
        "name": "Qwen3 8B",
        "params": "8B · Q4_K_M",
        "size": "约 5 GB",
        "need": "8G 显存 / 16G 内存",
        "pros": "速度和质量平衡，日常够用",
        "repo": "Qwen/Qwen3-8B-GGUF",
        "model": "Qwen3-8B-Q4_K_M.gguf",
    },
    {
        "key": "q3_14b",
        "name": "Qwen3 14B",
        "params": "14B · Q4_K_M",
        "size": "约 9 GB",
        "need": "12G 显存 / 24G 内存",
        "pros": "写作接近云端水平，五段结构稳（推荐）",
        "repo": "Qwen/Qwen3-14B-GGUF",
        "model": "Qwen3-14B-Q4_K_M.gguf",
    },
    {
        "key": "q25_14b",
        "name": "Qwen2.5 14B",
        "params": "14B · Q4_K_M",
        "size": "约 9 GB",
        "need": "12G 显存 / 24G 内存",
        "pros": "经典款，中文输出稳定，不乱加英文",
        "repo": "bartowski/Qwen2.5-14B-Instruct-GGUF",
        "model": "Qwen2.5-14B-Instruct-Q4_K_M.gguf",
    },
    {
        "key": "q3_30ba3b",
        "name": "Qwen3 30B-A3B",
        "params": "30B MoE · Q4_K_M",
        "size": "约 18 GB",
        "need": "16G 显存 / 32G 内存（可混跑）",
        "pros": "激活只要 3B，速度接近 14B 但知识面更广",
        "repo": "Qwen/Qwen3-30B-A3B-GGUF",
        "model": "Qwen3-30B-A3B-Q4_K_M.gguf",
    },
    {
        "key": "q3_32b",
        "name": "Qwen3 32B",
        "params": "32B · Q4_K_M",
        "size": "约 19 GB",
        "need": "24G 显存 / 32G 内存",
        "pros": "本地最强，长视频的长篇归纳明显更稳；慢",
        "repo": "Qwen/Qwen3-32B-GGUF",
        "model": "Qwen3-32B-Q4_K_M.gguf",
    },
]


def label_of(entry: dict) -> str:
    return f"{entry['name']}（{entry['params']}）"


def models_dir() -> Path:
    d = _paths.MODELS_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_path(entry: dict) -> Path:
    return models_dir() / entry["model"]


def mmproj_path(entry: dict) -> Path:
    return models_dir() / entry["mmproj"]


def installed(entry: dict) -> bool:
    if not model_path(entry).exists():
        return False
    return ("mmproj" not in entry) or mmproj_path(entry).exists()


def _size(url: str) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="HEAD")
    with urllib.request.urlopen(req, timeout=25) as r:
        return int(r.headers.get("Content-Length") or 0)


def _fetch(url: str, dst: Path, progress) -> None:
    total = _size(url)
    n = 4
    done = [0] * n
    lock = threading.Lock()
    stop = threading.Event()

    def worker(i: int, fh) -> None:
        start = total * i // n
        end = total * (i + 1) // n - 1
        pos = start
        while pos <= end and not stop.is_set():
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0", "Range": f"bytes={pos}-{end}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    while pos <= end and not stop.is_set():
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        with lock:
                            fh.seek(pos)
                            fh.write(chunk)
                        pos += len(chunk)
                        done[i] = pos - start
                        if progress:
                            progress(sum(done), total)
            except Exception:
                time.sleep(1)

    tmp = dst.with_suffix(dst.suffix + ".part")
    with open(tmp, "wb") as fh:
        fh.truncate(total)
        ts = [threading.Thread(target=worker, args=(i, fh), daemon=True) for i in range(n)]
        for t in ts:
            t.start()
        while any(t.is_alive() for t in ts):
            time.sleep(0.4)
            if sum(done) >= total - (1 << 20):
                stop.set()
                break
        stop.set()
        for t in ts:
            t.join(timeout=5)
    tmp.replace(dst)


def download(entry: dict, progress=None) -> list[Path]:
    """下载这个模型需要的所有文件，返回路径列表。"""
    names = [entry["model"]] + ([entry["mmproj"]] if "mmproj" in entry else [])
    out = []
    for name in names:
        dst = models_dir() / name
        if dst.exists() and dst.stat().st_size > 1024:
            out.append(dst)
            continue
        _fetch(MIRROR.format(repo=entry["repo"], name=name), dst, progress)
        out.append(dst)
    return out
