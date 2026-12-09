# -*- coding: utf-8 -*-
"""Playwright profile 的互斥锁。

同一个 profile 不能被两个 Chromium 同时打开——轻则取不到数据，重则 Cookie 被写坏、
账号直接掉线。所以这里既有进程内线程锁，也有跨进程的文件锁。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import paths as _paths

_LOCK_FILE = _paths.DATA / "browser.lock"


class _Lock:
    def __init__(self) -> None:
        self._thread_lock = threading.Lock()
        self._fh = None

    def __enter__(self):
        self._thread_lock.acquire()
        try:
            _LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(_LOCK_FILE, "a+")
            import msvcrt

            deadline = time.time() + 300
            while time.time() < deadline:
                try:
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
                    return self
                except OSError:
                    time.sleep(0.4)
        except Exception:
            pass
        return self

    def __exit__(self, *exc):
        try:
            if self._fh:
                import msvcrt

                try:
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                except Exception:
                    pass
                self._fh.close()
                self._fh = None
        finally:
            try:
                self._thread_lock.release()
            except Exception:
                pass
        return False


LOCK = _Lock()
