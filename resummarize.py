# -*- coding: utf-8 -*-
"""用已有的 raw 素材，重新生成 笔记.md（不重跑视频）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import dyvid  # noqa: E402

note_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else sorted(
    (p for p in dyvid.OUT_ROOT.iterdir() if (p / "笔记.md").exists()),
    key=lambda p: (p / "笔记.md").stat().st_mtime, reverse=True)[0]
raw = note_dir / "raw"
segs = json.loads((raw / "transcript.json").read_text(encoding="utf-8"))
frames = json.loads((raw / "frames.json").read_text(encoding="utf-8"))
probe = json.loads((raw / "probe.json").read_text(encoding="utf-8"))
src = json.loads((raw / "source.json").read_text(encoding="utf-8"))

meta = {
    "title": src.get("title") or note_dir.name.split("_", 1)[-1],
    "url": src.get("url") or "",
    "duration": segs[-1]["end"] if segs else 60,
    "mode_label": f"口播为主（{probe.get('chars_per_min', 0)} 字/分钟）",
}
ep = dyvid.summary_endpoint(dyvid.load_config(), dyvid.API_DEFAULT)
print("model:", ep["model"], "| 段数:", len(segs), "| 帧:", len(frames))
conclusion = dyvid.summarize(meta, segs, frames, ep)
print(conclusion.get("overview", ""))
for ch in conclusion.get("chapters", []):
    print(f"  {ch['t']}  {ch['title']}  {ch['desc']}")
out = dyvid.render(meta, probe, segs, frames, conclusion, note_dir)
print("写入:", out)
