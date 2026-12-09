# -*- coding: utf-8 -*-
"""所有路径集中在这里。

默认：代码在仓库里，运行数据在仓库下的 data/（已 gitignore）。
想让数据放到别处（或模型、笔记目录在别处），在 config.json 里加 paths 段覆盖，例如：

  "paths": {
    "data_dir": "D:/dyvid-data",
    "notes_dir": "D:/我的视频笔记",
    "models_dir": "E:/models",
    "llama_dir": "C:/llama/llama.cpp-build"
  }
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
REPO = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
CONFIG_PATH = REPO / "config.json"


def _load() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


_cfg = _load()
_paths = _cfg.get("paths") or {}


def _dir(key: str, default: Path) -> Path:
    raw = _paths.get(key)
    return Path(raw) if raw else default


# ---- 运行数据（不进仓库）----
DATA = _dir("data_dir", REPO / "data")
WORK = DATA / "work"
CACHE = WORK / "cache"
COVERS = DATA / "covers"
TMP = DATA / "tmp"
FAV_CACHE = DATA / "favorites.json"
API_KEY_FILE = _dir("api_key_file", DATA / "api_key.txt")
VISION_KEY_FILE = _dir("vision_key_file", DATA / "vision_key.txt")
APP_LOG = DATA / "app.log"
AVATAR = DATA / "avatar.png"

# ---- 外部依赖与产出 ----
TOOLS = REPO.parent
NOTES_DIR = _dir("notes_dir", (DATA / "notes") if FROZEN else TOOLS.parent / "视频笔记")
PROFILE = _dir("profile_dir", (DATA / "profile") if FROZEN else TOOLS / "dy-collect" / "profile")

MODELS_DIR = _dir("models_dir", DATA / "models")
_local = _cfg.get("local") or {}


def _file(key: str, default: Path) -> Path:
    raw = _local.get(key)
    return Path(raw) if raw else default


MODEL = _file("model", MODELS_DIR / "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf")
MMPROJ = _file("mmproj", MODELS_DIR / "mmproj-Qwen2.5-VL-7B-Instruct-Q8_0.gguf")
SUMMARY_MODEL = _file("summary_model", MODELS_DIR / "_未配置_.gguf")
LLAMA_DIR = _dir(
    "llama_dir",
    (DATA / "llama") if FROZEN else
    TOOLS / "LMStudio" / "resources" / "app" / ".webpack-bionic" / "bin"
    / "extensions" / "backends" / "llama.cpp-win-x86_64-vulkan-avx2-2.84.0",
)
LLAMA_SERVER = _file("llama_server", LLAMA_DIR / "llama-server.exe")


def ensure_dirs() -> None:
    for d in (DATA, WORK, CACHE, COVERS, TMP):
        d.mkdir(parents=True, exist_ok=True)
