# -*- coding: utf-8 -*-
"""验证总结用的 API 配置是否可用：发一句极短的请求。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import dyvid  # noqa: E402

cfg = dyvid.load_config()
ep = dyvid.summary_endpoint(cfg, dyvid.API_DEFAULT)
print("mode   :", (cfg.get("summary") or {}).get("mode", "local"))
print("url    :", ep["url"])
print("model  :", ep["model"])
print("key    :", "已读到" if ep.get("key") else "没读到（放 tools\\dyvid\\api_key.txt）")

if ep["url"] == dyvid.API_DEFAULT:
    print("当前是本地模式，不测 API。")
    sys.exit(0)

out = dyvid._chat(ep, "只回复两个字：可用", 20)
print("回复   :", out[:200])
