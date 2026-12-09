# -*- coding: utf-8 -*-
"""打包后没有控制台，把 stdout/stderr 重定向到 data/stdout.log，方便排查。"""
import sys
from pathlib import Path

try:
    if getattr(sys, "frozen", False) and (sys.stdout is None or sys.stderr is None):
        base = Path(sys.executable).resolve().parent
        (base / "data").mkdir(parents=True, exist_ok=True)
        f = open(base / "data" / "stdout.log", "a", buffering=1,
                 encoding="utf-8", errors="replace")
        sys.stdout = sys.stderr = f
except Exception:
    pass
