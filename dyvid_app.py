# -*- coding: utf-8 -*-
"""打包入口：带 --pipeline 时跑命令行流水线，否则开图形界面。

打包成无控制台程序后看不到 traceback，所以这里把所有异常写进 data/crash.log，
方便用户把日志发回来。
"""
import sys
import traceback
from pathlib import Path


def _crash(exc: BaseException) -> None:
    try:
        base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) \
            else Path(__file__).resolve().parent
        log = base / "data" / "crash.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write("=" * 60 + "\n")
            f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    except Exception:
        pass


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--pipeline":
        sys.argv.pop(1)
        from dyvid import main as pipeline_main

        return pipeline_main()

    from app import run_gui

    return run_gui()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001
        _crash(exc)
        raise
