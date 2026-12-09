# -*- coding: utf-8 -*-
"""dyvid 桌面版：收藏库（封面网格 + 总结状态）+ 手动处理。"""
from __future__ import annotations

import os
import json
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from datetime import datetime
from pathlib import Path

import customtkinter as ctk
from PIL import Image

import favorites as fav
import localmodels
import login as dy_login
import paths as _paths

HERE = _paths.REPO
SCRIPT = HERE / "dyvid.py"
FROZEN = getattr(sys, "frozen", False)
if FROZEN:
    PY = Path(sys.executable)
else:
    _py_dir = Path(sys.executable).parent
    PY = _py_dir / ("python.exe" if (_py_dir / "python.exe").exists() else "pythonw.exe")
OUT_ROOT = _paths.NOTES_DIR


def pipeline_cmd(target: str, extra: list[str]) -> list[str]:
    """打包后跑自己（--pipeline），源码模式跑 dyvid.py。"""
    if FROZEN:
        return [str(PY), "--pipeline", target, *extra]
    return [str(PY), str(SCRIPT), target, *extra]

ICON = HERE / "dy.ico"
CFG_PATH = _paths.CONFIG_PATH
KEY_PATH = _paths.API_KEY_FILE
VISION_KEY_PATH = _paths.VISION_KEY_FILE

ENV = dict(os.environ)
ENV.update({
    "TEMP": str(_paths.TMP),
    "TMP": str(_paths.TMP),
    "HF_HOME": str(_paths.TOOLS / "hf-cache"),
    "HF_ENDPOINT": "https://hf-mirror.com",
    "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
    "PYTHONIOENCODING": "utf-8",
})
_paths.ensure_dirs()
os.environ.update({"TEMP": str(_paths.TMP), "TMP": str(_paths.TMP)})

BG = "#101113"
CARD = "#17181B"
CARD_SOFT = "#1E2024"
BORDER = "#26282C"
FG = "#E9E6DF"
MUTED = "#8B8F96"
ACCENT = "#D8A24A"
ACCENT_HOVER = "#E4B368"
BLUE = "#7FA6C9"
GHOST = "#22242A"
GHOST_HOVER = "#2C2F36"
DANGER = "#C4614F"

STAGES = ["解析", "下载", "探测", "抽帧", "理解", "合成"]
STAGE_HINTS = [
    ("解析页面", 0), ("下载视频", 1), ("下载音轨", 1), ("[2/5]", 2), ("[3/5]", 3),
    ("全量转写", 3), ("[4/5]", 4), ("[5/5]", 5),
]
FONT = "Noto Sans SC"
NUM = "Bahnschrift"
COLS = 4


def num(size: int, bold: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(family=NUM, size=size, weight="bold" if bold else "normal")


def font(size: int, bold: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT, size=size, weight="bold" if bold else "normal")


def open_in_explorer(path: str) -> None:
    """pythonw 下 os.startfile 经常没反应，直接拉 explorer。"""
    p = Path(path)
    try:
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            subprocess.Popen(["explorer", str(p)])
    except Exception:
        try:
            os.startfile(str(p))
        except Exception:
            pass


def cover_image(path: str, w: int = 244, h: int = 137):
    try:
        im = Image.open(path).convert("RGB")
    except Exception:
        return None
    sw, sh = im.size
    target = w / h
    if sw / sh > target:
        nw = int(sh * target)
        im = im.crop(((sw - nw) // 2, 0, (sw + nw) // 2, sh))
    else:
        nh = int(sw / target)
        im = im.crop((0, (sh - nh) // 2, sw, (sh + nh) // 2))
    # 先缩到 2 倍显示尺寸：滚动时不用每次拿原图重采样，内存也小很多
    im = im.resize((w * 2, h * 2), Image.LANCZOS)
    return ctk.CTkImage(im, size=(w, h))


def note_time(note_dir: str) -> str:
    """笔记的生成时间：今年的只显示 月-日 时:分。"""
    if not note_dir:
        return ""
    try:
        ts = (Path(note_dir) / "笔记.md").stat().st_mtime
    except Exception:
        return ""
    t = datetime.fromtimestamp(ts)
    return t.strftime("%m-%d %H:%M") if t.year == datetime.now().year else t.strftime("%Y-%m-%d %H:%M")


_scroll_anim: dict = {}


def scroll_canvas(canvas, event, step: int = 260) -> None:
    """按像素平滑滚动：一档滚轮走 step 像素，分几帧缓动过去，不是一帧一跳。"""
    try:
        top, bottom = canvas.yview()
        if bottom - top >= 0.999:
            return
        bbox = canvas.bbox("all")
        if not bbox:
            return
        total = max(1, bbox[3] - bbox[1])
        view = max(1, canvas.winfo_height())
        notch = int(-event.delta / 120) or (-1 if event.delta > 0 else 1)
        frac = step / total

        prev = _scroll_anim.pop(canvas, None)
        if prev:  # 上一段还没滚完，接着它的落点走
            start = prev["target"]
        else:
            start = top
        target = min(max(start + notch * frac, 0.0), max(0.0, 1 - view / total))
        _scroll_anim[canvas] = {"target": target, "pos": top}
        _animate_scroll(canvas, 0)
    except Exception:
        pass


def _animate_scroll(canvas, frame: int) -> None:
    """8 帧缓出，约 130ms 滚完。"""
    state = _scroll_anim.get(canvas)
    if not state:
        return
    frames = 8
    try:
        top = canvas.yview()[0]
    except Exception:
        return
    remain = state["target"] - top
    if abs(remain) < 0.0008 or frame >= frames:
        try:
            canvas.yview_moveto(state["target"])
        except Exception:
            pass
        _scroll_anim.pop(canvas, None)
        return
    ease = 1 - (1 - (frame + 1) / frames) ** 2  # ease-out
    try:
        canvas.yview_moveto(top + remain * ease * 0.55)
    except Exception:
        return
    canvas.after(16, lambda: _animate_scroll(canvas, frame + 1))


class LoginPill(ctk.CTkFrame):
    def __init__(self, master, on_login, on_refresh, on_switch):
        super().__init__(master, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER)
        self.on_login, self.on_refresh, self.on_switch = on_login, on_refresh, on_switch
        self.avatar = ctk.CTkLabel(self, text="", width=26, height=26)
        self.avatar.pack(side="left", padx=(10, 6), pady=7)
        self.dot = ctk.CTkLabel(self, text="●", font=font(12), text_color=MUTED, width=10)
        self.dot.pack(side="left")
        self.name = ctk.CTkLabel(self, text="检查中…", font=font(12), text_color=MUTED)
        self.name.pack(side="left", padx=(5, 8))
        self.switch = ctk.CTkButton(self, text="换账号", width=58, height=26, corner_radius=8,
                                    fg_color=GHOST, hover_color=GHOST_HOVER, font=font(11),
                                    command=self.on_switch)
        self.switch.pack(side="left", padx=(0, 6))
        self.btn = ctk.CTkButton(self, text="刷新", width=50, height=26, corner_radius=8,
                                 fg_color=GHOST, hover_color=GHOST_HOVER, font=font(12),
                                 command=self._click)
        self.btn.pack(side="left", padx=(0, 8))
        self.logged = False

    def _click(self):
        (self.on_refresh if self.logged else self.on_login)()

    def set_busy(self, text="检查中…"):
        self.dot.configure(text_color=MUTED)
        self.name.configure(text=text, text_color=MUTED)
        self.btn.configure(state="disabled")

    def set_result(self, info: dict):
        self.btn.configure(state="normal")
        self.logged = bool(info.get("logged_in"))
        self.switch.configure(state="normal" if self.logged else "disabled")
        if self.logged:
            self.dot.configure(text_color=ACCENT)
            self.name.configure(text=info.get("nickname") or "已登录", text_color=FG)
            self.btn.configure(text="刷新")
            path = info.get("avatar_file")
            if path and Path(path).exists():
                try:
                    self._avatar_img = ctk.CTkImage(Image.open(path), size=(24, 24))
                    self.avatar.configure(image=self._avatar_img, text="")
                except Exception:
                    self.avatar.configure(text="")
        else:
            self.dot.configure(text_color=DANGER)
            self.name.configure(text="未登录", text_color=MUTED)
            self.btn.configure(text="登录")
            self._avatar_img = None
            self.avatar.configure(image=None, text="")


class App(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)
        self.title("dyvid · 视频笔记")
        self.geometry("1200x860")
        self.minsize(1000, 720)
        try:
            self.iconbitmap(str(ICON))
        except Exception:
            pass

        self.proc = None
        self.q: queue.Queue[str] = queue.Queue()
        self.note = ""
        self.started_at = 0.0
        self.items: list[dict] = []
        self.selected: set[str] = set()
        self.filter = "全部"
        self.current_id = ""
        self.batch_stop = False
        self.batch_proc = None
        self.batch_running = False
        self.queue: list[dict] = []
        self.queue_current: dict | None = None
        self._batch_total = 0
        self._batch_done = 0
        self._thumbs: list = []
        self._queue_rows: list = []
        self.check_vars: dict[str, tk.BooleanVar] = {}
        self._drag: dict | None = None
        self._drag_timer = None
        self.stage_labels: list[ctk.CTkLabel] = []

        self._build_header()
        self._build_tabs()
        self._build_library()
        self.work = None  # 手动处理页第一次切过去时才建，省启动时间
        self.show_tab("收藏库")

        self.after(120, self.drain)
        self.after(60, self.show_cached_items)      # 先出缓存，秒开
        self.after(300, self._bind_scroll_area)
        self.after(900, self.load_favorites_async)  # 后台刷新真实列表
        self.after(1600, self.refresh_login_async)  # 登录检查放最后，别抢浏览器锁

    # ---------------- 头部 ----------------
    def _build_header(self):
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=24, pady=(18, 10))
        left = ctk.CTkFrame(head, fg_color="transparent")
        left.pack(side="left")
        try:
            ctk.CTkLabel(left, text="", image=ctk.CTkImage(Image.open(ICON), size=(36, 36))).pack(
                side="left", padx=(0, 11))
        except Exception:
            pass
        t = ctk.CTkFrame(left, fg_color="transparent")
        t.pack(side="left")
        ctk.CTkLabel(t, text="dyvid", font=font(21, True), text_color=FG, anchor="w").pack(anchor="w")
        ctk.CTkLabel(t, text="把视频变成能读的笔记", font=font(12), text_color=MUTED,
                     anchor="w").pack(anchor="w")
        self.pill = LoginPill(head, self.login_async, self.refresh_login_async, self.switch_account_async)
        self.pill.pack(side="right")
        ctk.CTkButton(head, text="设置", width=56, height=30, corner_radius=9, fg_color=GHOST,
                      hover_color=GHOST_HOVER, font=font(12),
                      command=self.open_settings).pack(side="right", padx=(0, 10))

    def _build_tabs(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=24, pady=(2, 10))
        self.tabs = ctk.CTkSegmentedButton(
            bar, values=["收藏库", "手动处理"], font=font(13), height=34, corner_radius=10,
            fg_color=CARD, selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
            unselected_color=CARD, unselected_hover_color=GHOST_HOVER, text_color=FG,
            command=self.show_tab,
        )
        self.tabs.set("收藏库")
        self.tabs.pack(side="left")

    def show_tab(self, name: str):
        self.current_tab = name
        if name == "手动处理" and self.work is None:
            self._build_work()  # 首次进入才构建
        self.library.pack_forget()
        if self.work is not None:
            self.work.pack_forget()
        (self.library if name == "收藏库" else self.work).pack(fill="both", expand=True, padx=24, pady=(0, 18))
        if name == "收藏库" and self.items:
            self.refresh_status()

    def _bind_scroll_area(self):
        """CTk 自己在 canvas 上绑了滚轮，先解掉，避免两套绑定同时生效。"""
        canvas = getattr(self.grid, "_parent_canvas", None)
        if canvas is not None:
            try:
                canvas.unbind("<MouseWheel>")
            except Exception:
                pass

            def handler(event):
                scroll_canvas(canvas, event, 320)
                return "break"

            canvas.bind("<MouseWheel>", handler)

    def _on_wheel(self, event):
        """卡片不是滚动容器，滚轮事件落不到画布上，这里统一接管。

        只处理主窗口：否则笔记弹窗里滚动会连带把收藏库一起滚。
        """
        try:
            if event.widget.winfo_toplevel() is not self:
                return
        except Exception:
            return
        if getattr(self, "current_tab", "") != "收藏库":
            return
        try:
            scroll_canvas(self.grid._parent_canvas, event, 320)
        except Exception:
            pass

    # ---------------- 设置 ----------------
    def open_settings(self):
        cfg = {}
        try:
            cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
        vis = cfg.get("vision") or {}
        summ = cfg.get("summary") or {}
        _picked: dict[str, str] = {}

        def read_key(path: Path) -> str:
            try:
                return path.read_text(encoding="utf-8").strip()
            except Exception:
                return ""

        v_key = read_key(VISION_KEY_PATH)
        s_key = read_key(KEY_PATH)

        win = ctk.CTkToplevel(self)
        win.title("设置 · 用哪个模型")
        win.geometry("660x800+{}+{}".format(self.winfo_rootx() + 70, self.winfo_rooty() + 20))
        win.configure(fg_color=BG)
        try:
            win.iconbitmap(str(ICON))
        except Exception:
            pass
        win.transient(self)
        win.after(50, lambda: (win.lift(), win.focus_force(), win.attributes("-topmost", True)))
        win.after(400, lambda: win.attributes("-topmost", False))

        bar = ctk.CTkFrame(win, fg_color="transparent")
        bar.pack(side="bottom", fill="x", padx=22, pady=(8, 16))
        status = ctk.CTkLabel(win, text="", font=font(12), text_color=MUTED, anchor="w")
        status.pack(side="bottom", anchor="w", padx=22)

        body = ctk.CTkScrollableFrame(win, fg_color="transparent",
                                      scrollbar_button_color=GHOST,
                                      scrollbar_button_hover_color=GHOST_HOVER)
        body.pack(fill="both", expand=True, padx=10, pady=(8, 0))

        def section(title: str, hint: str):
            card = ctk.CTkFrame(body, fg_color=CARD, corner_radius=12, border_width=1,
                                border_color=BORDER)
            card.pack(fill="x", padx=6, pady=(10, 6))
            ctk.CTkLabel(card, text=title, font=font(14, True), text_color=FG,
                         anchor="w").pack(anchor="w", padx=14, pady=(12, 2))
            ctk.CTkLabel(card, text=hint, font=font(11), text_color=MUTED, anchor="w",
                         justify="left", wraplength=560).pack(anchor="w", padx=14)
            return card

        def field(parent, label: str, value: str, placeholder: str = ""):
            ctk.CTkLabel(parent, text=label, font=font(12), text_color=MUTED, anchor="w").pack(
                anchor="w", padx=14, pady=(8, 3))
            e = ctk.CTkEntry(parent, height=36, corner_radius=9, font=font(12),
                             fg_color=CARD_SOFT, border_color=BORDER, placeholder_text=placeholder)
            e.pack(fill="x", padx=14)
            if value:
                e.insert(0, value)
            return e

        def local_picker(parent, entries, kind: str, current: str):
            """下拉选模型 + 一键下载 + 配置要求说明。"""
            box = ctk.CTkFrame(parent, fg_color="transparent")
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=(10, 4))
            ctk.CTkLabel(row, text="模型", font=font(12), text_color=MUTED).pack(
                side="left", padx=(0, 8))
            labels = [localmodels.label_of(e) for e in entries] + ["选择本地文件…"]
            om = ctk.CTkOptionMenu(row, values=labels, width=300, height=34, corner_radius=9,
                                   font=font(11), fg_color=CARD_SOFT, button_color=CARD_SOFT,
                                   button_hover_color=GHOST_HOVER, dropdown_fg_color=CARD_SOFT,
                                   dropdown_hover_color=GHOST_HOVER, text_color=FG)
            om.set(current if current in labels else labels[0])
            om.pack(side="left")
            dl = ctk.CTkButton(row, text="下载", width=64, height=34, corner_radius=9,
                               fg_color=ACCENT, hover_color=ACCENT_HOVER, font=font(11))
            dl.pack(side="left", padx=(8, 0))
            info = ctk.CTkLabel(box, text="", font=font(10), text_color=MUTED, anchor="w",
                                justify="left", wraplength=560)
            info.pack(anchor="w", padx=14, pady=(0, 10))

            def find(lb: str):
                for e in entries:
                    if localmodels.label_of(e) == lb:
                        return e
                return None

            def refresh(lb: str | None = None):
                lb = lb or om.get()
                ent = find(lb)
                if ent is None:
                    info.configure(text="手动指定已有的 .gguf；选了文件就不用下载")
                    dl.configure(state="disabled", text="下载")
                    return
                ins = localmodels.installed(ent)
                info.configure(text=f"需要 {ent['need']}　·　{ent['size']}\n优点：{ent['pros']}")
                dl.configure(state="normal", text=("已下载" if ins else "下载"),
                             fg_color=(GHOST if ins else ACCENT),
                             hover_color=(GHOST_HOVER if ins else ACCENT_HOVER))
                if ins:
                    if kind == "vision":
                        _picked["model"] = str(localmodels.model_path(ent))
                        _picked["mmproj"] = str(localmodels.mmproj_path(ent))
                    else:
                        _picked["summary_model"] = str(localmodels.model_path(ent))

            def on_change(lb: str):
                ent = find(lb)
                if ent is None:
                    from tkinter import filedialog

                    p = filedialog.askopenfilename(title="选择 .gguf 模型",
                                                   filetypes=[("GGUF", "*.gguf")])
                    if p:
                        if kind == "vision":
                            _picked["model"] = p
                        else:
                            _picked["summary_model"] = p
                        info.configure(text=f"已选择：{Path(p).name}")
                    else:
                        om.set(labels[0])
                        refresh(labels[0])
                    return
                refresh(lb)

            def do_download():
                ent = find(om.get())
                if ent is None:
                    return
                dl.configure(state="disabled", text="下载中")
                status.configure(text=f"开始下载 {ent['name']} …", text_color=MUTED)

                def prog(got, total):
                    pct = int(got / max(total, 1) * 100)
                    win.after(0, lambda: status.configure(
                        text=f"{ent['name']}  {got/1e6:.0f}/{total/1e6:.0f} MB（{pct}%）",
                        text_color=MUTED))

                def run():
                    try:
                        localmodels.download(ent, prog)
                        win.after(0, lambda: refresh(om.get()))
                        win.after(0, lambda: status.configure(
                            text=f"{ent['name']} 下好了，点「保存」生效", text_color=ACCENT))
                    except Exception as exc:
                        win.after(0, lambda: status.configure(
                            text=f"下载失败：{type(exc).__name__}", text_color=DANGER))
                        win.after(0, lambda: dl.configure(state="normal", text="下载"))

                threading.Thread(target=run, daemon=True).start()

            dl.configure(command=do_download)
            om.configure(command=on_change)
            refresh(current)
            return box

        def current_label(entries, filename: str) -> str:
            for e in entries:
                if e["model"] == filename:
                    return localmodels.label_of(e)
            return localmodels.label_of(entries[0]) if entries else ""

        # ---- 看画面 ----
        card_v = section("看画面（逐帧理解）",
                         "决定笔记里对画面的描述准不准。本地模型免费、需要显卡；云端 API 免显卡、按量计费。")
        seg_v = ctk.CTkSegmentedButton(card_v, values=["本地模型", "云端 API"], font=font(12),
                                       height=32, corner_radius=9, fg_color=CARD_SOFT,
                                       selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
                                       unselected_color=CARD_SOFT,
                                       unselected_hover_color=GHOST_HOVER, text_color=FG)
        seg_v.set("云端 API" if vis.get("mode") == "api" else "本地模型")
        seg_v.pack(anchor="w", padx=14, pady=(10, 0))
        v_local = local_picker(card_v, localmodels.VISION, "vision",
                               current_label(localmodels.VISION, _paths.MODEL.name))
        v_api = ctk.CTkFrame(card_v, fg_color="transparent")
        v_base = field(v_api, "API 地址", vis.get("api_base", ""),
                       "例如 https://ark.cn-beijing.volces.com/api/v3/chat/completions")
        v_model = field(v_api, "模型名", vis.get("api_model", ""), "例如 doubao-1.5-vision-pro")
        v_keye = field(v_api, "API Key", v_key, "只存在本机")
        v_keye.configure(show="*")
        ctk.CTkFrame(v_api, height=12, fg_color="transparent").pack()

        # ---- 写笔记 ----
        card_s = section("写笔记（生成笔记）", "把素材读懂、按五段结构写成笔记。云端质量好，本地不花钱。")
        seg_s = ctk.CTkSegmentedButton(card_s, values=["云端 API", "本地模型"], font=font(12),
                                       height=32, corner_radius=9, fg_color=CARD_SOFT,
                                       selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
                                       unselected_color=CARD_SOFT,
                                       unselected_hover_color=GHOST_HOVER, text_color=FG)
        seg_s.set("本地模型" if summ.get("mode") == "local" else "云端 API")
        seg_s.pack(anchor="w", padx=14, pady=(10, 0))
        s_local = local_picker(card_s, localmodels.TEXT, "text",
                               current_label(localmodels.TEXT, _paths.SUMMARY_MODEL.name))
        s_api = ctk.CTkFrame(card_s, fg_color="transparent")
        s_base = field(s_api, "API 地址", summ.get("api_base", "https://api.deepseek.com/chat/completions"),
                       "https://api.deepseek.com/chat/completions")
        s_model = field(s_api, "模型名", summ.get("api_model", "deepseek-chat"), "deepseek-chat")
        s_keye = field(s_api, "API Key", s_key, "只存在本机")
        s_keye.configure(show="*")
        ctk.CTkFrame(s_api, height=12, fg_color="transparent").pack()

        def toggle(seg, local_frame, api_frame):
            if seg.get() == "本地模型":
                api_frame.pack_forget()
                local_frame.pack(fill="x")
            else:
                local_frame.pack_forget()
                api_frame.pack(fill="x")

        seg_v.configure(command=lambda _v: toggle(seg_v, v_local, v_api))
        seg_s.configure(command=lambda _v: toggle(seg_s, s_local, s_api))
        toggle(seg_v, v_local, v_api)
        toggle(seg_s, s_local, s_api)

        # ---- 运行环境 ----
        card_env = section("本地运行环境", "跑本地模型需要 llama.cpp 的 llama-server。已经有就选一下，路径会记到配置里。")
        row_sv = ctk.CTkFrame(card_env, fg_color="transparent")
        row_sv.pack(fill="x", padx=14, pady=(10, 12))
        lbl_sv = ctk.CTkLabel(
            row_sv,
            text=f"llama-server：…/{_paths.LLAMA_SERVER.parent.name}/{_paths.LLAMA_SERVER.name}",
            font=font(10), text_color=MUTED, anchor="w", justify="left", wraplength=430)
        lbl_sv.pack(side="left", fill="x", expand=True)

        def pick_sv():
            from tkinter import filedialog

            p = filedialog.askopenfilename(title="选择 llama-server.exe",
                                           filetypes=[("llama-server", "llama-server.exe"), ("exe", "*.exe")])
            if p:
                lbl_sv.configure(text=f"llama-server：{p}")
                _picked["llama_server"] = p

        ctk.CTkButton(row_sv, text="选择…", width=64, height=26, corner_radius=8,
                      fg_color=GHOST, hover_color=GHOST_HOVER, font=font(11),
                      command=pick_sv).pack(side="right")

        def do_save():
            cfg2 = {}
            try:
                cfg2 = json.loads(CFG_PATH.read_text(encoding="utf-8"))
            except Exception:
                pass
            cfg2["vision"] = {
                "mode": "api" if seg_v.get() == "云端 API" else "local",
                "api_base": v_base.get().strip(),
                "api_model": v_model.get().strip(),
                "api_key_file": VISION_KEY_PATH.name,
            }
            cfg2["summary"] = {
                "mode": "local" if seg_s.get() == "本地模型" else "api",
                "api_base": s_base.get().strip(),
                "api_model": s_model.get().strip(),
                "api_key_file": KEY_PATH.name,
            }
            local_cfg = dict(cfg2.get("local") or {})
            local_cfg.update({k: v for k, v in _picked.items() if v})
            if local_cfg:
                cfg2["local"] = local_cfg
            CFG_PATH.write_text(json.dumps(cfg2, ensure_ascii=False, indent=2), encoding="utf-8")
            if v_keye.get().strip():
                VISION_KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
                VISION_KEY_PATH.write_text(v_keye.get().strip(), encoding="utf-8")
            if s_keye.get().strip():
                KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
                KEY_PATH.write_text(s_keye.get().strip(), encoding="utf-8")
            status.configure(text="已保存，下次处理就用这个。", text_color=ACCENT)
            self._log("settings saved")

        def do_test():
            status.configure(text="测试中…", text_color=MUTED)
            targets = []
            if seg_v.get() == "云端 API" and v_base.get().strip():
                targets.append(("看画面", v_base.get().strip(), v_model.get().strip(), v_keye.get().strip()))
            if seg_s.get() == "云端 API" and s_base.get().strip():
                targets.append(("写笔记", s_base.get().strip(), s_model.get().strip(), s_keye.get().strip()))

            def run():
                if not targets:
                    win.after(0, lambda: status.configure(text="当前都是本地模型，不用测 API", text_color=MUTED))
                    return
                out = []
                for name, b, m, k in targets:
                    r = self._api_ping(b, m, k)
                    out.append(f"{name}：{r}")
                txt = " ｜ ".join(out)[:160]
                ok = all("失败" not in o for o in out)
                win.after(0, lambda: status.configure(text=txt, text_color=ACCENT if ok else DANGER))

            threading.Thread(target=run, daemon=True).start()

        ctk.CTkButton(bar, text="保存", width=96, height=36, corner_radius=10, fg_color=ACCENT,
                      hover_color=ACCENT_HOVER, font=font(13, True), command=do_save).pack(side="right")
        ctk.CTkButton(bar, text="测试连接", width=96, height=36, corner_radius=10, fg_color=GHOST,
                      hover_color=GHOST_HOVER, font=font(13), command=do_test).pack(side="right", padx=(0, 10))
        ctk.CTkButton(bar, text="关闭", width=72, height=36, corner_radius=10, fg_color=GHOST,
                      hover_color=GHOST_HOVER, font=font(13), command=win.destroy).pack(side="right", padx=(0, 10))

    @staticmethod
    def _api_ping(base: str, model: str, key: str) -> str:
        body = json.dumps({"model": model, "max_tokens": 10,
                           "messages": [{"role": "user", "content": "只回复两个字：可用"}]}).encode()
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(base, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read().decode("utf-8", "replace"))
            return "OK · " + out["choices"][0]["message"]["content"].strip()[:40]
        except Exception as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:120]
            except Exception:
                pass
            return f"失败：{type(exc).__name__} {detail}"

    # ---------------- 收藏库 ----------------
    def _build_library(self):
        self.library = ctk.CTkFrame(self, fg_color="transparent")

        bar = ctk.CTkFrame(self.library, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 8))
        self.refresh_btn = ctk.CTkButton(bar, text="刷新收藏", width=100, height=32, corner_radius=9,
                                         fg_color=GHOST, hover_color=GHOST_HOVER, font=font(12),
                                         command=lambda: self.load_favorites_async(force=True))
        self.refresh_btn.pack(side="left")
        self.status_btn = ctk.CTkButton(bar, text="刷新状态", width=100, height=32, corner_radius=9,
                                        fg_color=GHOST, hover_color=GHOST_HOVER, font=font(12),
                                        command=lambda: self.refresh_status(silent=False))
        self.status_btn.pack(side="left", padx=(8, 0))
        self.filter_menu = ctk.CTkOptionMenu(
            bar, values=["全部", "未总结", "已总结"], width=104, height=32, corner_radius=9,
            font=font(12), fg_color=CARD, button_color=CARD, button_hover_color=GHOST_HOVER,
            dropdown_fg_color=CARD_SOFT, dropdown_hover_color=GHOST_HOVER,
            command=self.on_filter,
        )
        self.filter_menu.set("全部")
        self.filter_menu.pack(side="left", padx=(10, 0))
        self.lib_info = ctk.CTkLabel(bar, text="", font=font(12), text_color=MUTED)
        self.lib_info.pack(side="left", padx=14)

        self.batch_btn = ctk.CTkButton(bar, text="批量总结 (0)", width=120, height=32, corner_radius=9,
                                       fg_color=ACCENT, hover_color=ACCENT_HOVER, font=font(12, True),
                                       command=self.start_batch, state="disabled")
        self.batch_btn.pack(side="right")
        self.select_all_btn = ctk.CTkButton(bar, text="全选", width=64, height=32, corner_radius=9,
                                            fg_color=GHOST, hover_color=GHOST_HOVER, font=font(12),
                                            command=self.toggle_select_all_items)
        self.select_all_btn.pack(side="right", padx=(0, 8))
        self.select_pending_btn = ctk.CTkButton(bar, text="全选未总结", width=96, height=32,
                                                corner_radius=9, fg_color=GHOST,
                                                hover_color=GHOST_HOVER, font=font(12),
                                                command=self.toggle_select_pending)
        self.select_pending_btn.pack(side="right", padx=(0, 8))

        # 批量进度条（默认隐藏）
        self.progress_bar = ctk.CTkFrame(self.library, fg_color="transparent")
        self.pbar = ctk.CTkProgressBar(self.progress_bar, height=6, corner_radius=3,
                                       fg_color=CARD_SOFT, progress_color=ACCENT)
        self.pbar.set(0)
        self.pbar.pack(fill="x", pady=(0, 4))
        prow = ctk.CTkFrame(self.progress_bar, fg_color="transparent")
        prow.pack(fill="x")
        self.plabel = ctk.CTkLabel(prow, text="", font=font(12), text_color=MUTED, anchor="w")
        self.plabel.pack(side="left")
        self.stop_batch_btn = ctk.CTkButton(prow, text="停止", width=72, height=28, corner_radius=8,
                                            fg_color=GHOST, hover_color=GHOST_HOVER, font=font(12),
                                            command=self.stop_batch)
        self.stop_batch_btn.pack(side="right")

        self.grid = ctk.CTkScrollableFrame(self.library, fg_color="transparent",
                                           scrollbar_button_color=GHOST,
                                           scrollbar_button_hover_color=GHOST_HOVER)
        self.grid.pack(fill="both", expand=True)
        try:
            self.grid._parent_canvas.unbind("<MouseWheel>")  # 交给统一处理，避免双重滚动
        except Exception:
            pass
        for c in range(COLS):
            self.grid.grid_columnconfigure(c, weight=1, uniform="col")

        self.library_hint = ctk.CTkLabel(self.grid, text="正在读取收藏…", font=font(13), text_color=MUTED)
        self.library_hint.grid(row=0, column=0, columnspan=COLS, pady=40)

    def refresh_status(self, silent: bool = True):
        """只重扫本地笔记，更新「已总结/未总结」，不走网络。"""
        if not self.items:
            return
        done = fav.scan_done()
        changed = 0
        for it in self.items:
            n = done.get(str(it.get("id") or ""), "")
            if n != (it.get("note") or ""):
                it["note"] = n
                changed += 1
        if changed:
            self.render_cards()  # 只有状态真的变了才重建，省得每次切标签都重画
        if not silent:
            self.lib_info.configure(
                text=self.lib_info.cget("text") + f" · 刚刷新（{changed} 条变化）")

    def on_filter(self, value: str):
        self.filter = value
        self.render_cards()

    def _set_hint(self, text: str):
        try:
            self.library_hint.configure(text=text)
        except Exception:
            pass

    def load_favorites_async(self, force: bool = False):
        if self.items and not force:
            return
        if not self.items:
            self._set_hint("正在读取收藏…")
        self.refresh_btn.configure(state="disabled")
        threading.Thread(target=self._load_favorites, args=(force,), daemon=True).start()

    def show_cached_items(self):
        """先拿本地缓存把界面填上，几百毫秒就能看到封面。"""
        if self.items:
            return
        cached = fav.load_cache()
        if cached:
            self.apply_items(cached)

    def _load_favorites(self, force: bool):
        try:
            data = fav.fetch(24)
        except Exception as exc:
            self.after(0, lambda: self._set_hint(f"读取失败：{type(exc).__name__}"))
            self.after(0, lambda: self.refresh_btn.configure(state="normal"))
            return
        if not data:
            self.after(0, lambda: self._set_hint("没读到收藏：可能登录过期了，点右上角「登录」"))
            self.after(0, lambda: self.refresh_btn.configure(state="normal"))
            return
        self.after(0, lambda: self.apply_items(data))

    def apply_items(self, data: list[dict]):
        self.items = data
        self.refresh_btn.configure(state="normal")
        self.render_cards()

    def render_cards(self):
        canvas = getattr(self.grid, "_parent_canvas", None)
        self._render_top = 0.0
        if canvas is not None:
            try:
                self._render_top = canvas.yview()[0]
            except Exception:
                self._render_top = 0.0
        self._render_token = getattr(self, "_render_token", 0) + 1
        self.check_vars = {}
        for w in self.grid.winfo_children():
            w.destroy()
        shown = [it for it in self.items
                 if self.filter == "全部" or (self.filter == "已总结") == bool(it.get("note"))]
        done = sum(1 for it in self.items if it.get("note"))
        self.lib_info.configure(text=f"已总结 {done}/{len(self.items)} · 当前显示 {len(shown)} 条")
        if not shown:
            ctk.CTkLabel(self.grid, text="没有符合条件的视频", font=font(13), text_color=MUTED).grid(
                row=0, column=0, columnspan=COLS, pady=40)
            return
        self._render_list = shown
        self._render_pos = 0
        self._render_chunk(self._render_token)

    def _render_chunk(self, token: int, size: int = 8):
        """先画第一屏，剩下的分批补，避免一次性卡住。"""
        if token != getattr(self, "_render_token", -1):
            return
        shown = self._render_list
        end = min(self._render_pos + size, len(shown))
        for i in range(self._render_pos, end):
            self.make_card(shown[i], i // COLS, i % COLS)
        self._render_pos = end
        if end < len(shown):
            self.after(16, lambda: self._render_chunk(token))
            return
        self._bind_wheel(self.grid)
        self.update_batch_button()
        canvas = getattr(self.grid, "_parent_canvas", None)
        if canvas is not None and getattr(self, "_render_top", 0) > 0:
            self.after(15, lambda: canvas.yview_moveto(self._render_top))

    def _bind_wheel(self, widget):
        """卡片里的控件会吃掉滚轮事件，逐个挂上处理（并阻止继续冒泡，避免滚两次）。"""

        def handler(event):
            self._on_wheel(event)
            return "break"

        try:
            widget.bind("<MouseWheel>", handler)  # 覆盖式绑定，刷新多次也不会叠加
        except Exception:
            pass
        for child in widget.winfo_children():
            self._bind_wheel(child)

    def _wheel_to(self, scrollable):
        """让一个滚动容器内部的任意控件都能滚它自己。"""
        canvas = getattr(scrollable, "_parent_canvas", None)
        if canvas is None:
            return

        def handler(event):
            scroll_canvas(canvas, event, 320)
            return "break"

        def walk(w):
            try:
                w.bind("<MouseWheel>", handler)  # 覆盖式，切标签多次也不叠加
            except Exception:
                pass
            for c in w.winfo_children():
                walk(c)

        walk(scrollable)

    def make_card(self, it: dict, row: int, col: int):
        """一格底片：细线画幅 + 编号 + 标题，颜色全靠缩略图。"""
        done = bool(it.get("note"))
        card = ctk.CTkFrame(self.grid, fg_color="transparent", corner_radius=0)
        card.grid(row=row, column=col, padx=9, pady=(4, 16), sticky="nsew")

        idx = row * COLS + col + 1
        ctk.CTkLabel(card, text=f"{idx:02d}", font=num(10), text_color="#6E7278").pack(
            anchor="w", padx=1, pady=(0, 5))

        frame = ctk.CTkFrame(card, fg_color=CARD, corner_radius=6, border_width=1,
                             border_color=BORDER)
        frame.pack(fill="x")

        img = cover_image(it.get("cover_file") or "") if it.get("cover_file") else None
        if img:
            cover = ctk.CTkLabel(frame, text="", image=img, corner_radius=5)
            cover.pack(padx=1, pady=1)
        else:
            ph = ctk.CTkFrame(frame, height=135, corner_radius=5, fg_color=CARD_SOFT)
            ph.pack(fill="x", padx=1, pady=1)
            ph.pack_propagate(False)
            ctk.CTkLabel(ph, text="—", font=font(13), text_color=MUTED).pack(expand=True)
            cover = ph

        # 勾选框：压在画幅右上角，方角细边
        var = tk.BooleanVar(value=str(it.get("id")) in self.selected)
        self.check_vars[str(it.get("id"))] = var
        ctk.CTkCheckBox(
            frame, text="", width=18, height=18, checkbox_width=16, checkbox_height=16,
            border_width=1, corner_radius=3, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            checkmark_color="#151208", border_color="#4A4D53",
            variable=var, command=lambda d=it, v=var: self.toggle_select(d, v.get()),
        ).place(x=6, y=6, anchor="ne")

        title = it.get("title") or it.get("text") or "未命名"
        title_lbl = ctk.CTkLabel(
            card, text=title[:44] + ("…" if len(title) > 44 else ""), font=font(12),
            text_color=FG if done else "#C9C5BC", anchor="w", justify="left",
            wraplength=232, height=40)
        title_lbl.pack(fill="x", padx=1, pady=(9, 0))

        if done:
            for w in (cover, title_lbl):
                w.bind("<Button-1>", lambda _e, p=it["note"]: self.show_note(p))

        foot = ctk.CTkFrame(card, fg_color="transparent")
        foot.pack(fill="x", padx=1, pady=(6, 0))

        if done:  # 已总结：压成灰字，把注意力留给待办
            ctk.CTkLabel(foot, text="✓", font=num(10), text_color="#6E7278").pack(
                side="left", padx=(0, 3))
            ctk.CTkLabel(foot, text="已总结", font=font(10), text_color="#6E7278").pack(side="left")
            ctk.CTkLabel(foot, text=note_time(it.get("note", "")), font=num(10),
                         text_color="#565A60").pack(side="left", padx=(8, 0))
            ctk.CTkButton(foot, text="打开", width=34, height=22, corner_radius=3,
                          fg_color="transparent", hover_color=CARD_SOFT, font=font(11),
                          text_color=FG, command=lambda p=it["note"]: self.show_note(p)).pack(
                side="right")
            ctk.CTkButton(foot, text="重做", width=34, height=22, corner_radius=3,
                          fg_color="transparent", hover_color=CARD_SOFT, font=font(11),
                          text_color=MUTED,
                          command=lambda d=it: self.pick_item(d, auto_start=True)).pack(side="right")
        else:  # 未总结：一个小琥珀点 + 白字，强调色只出现在这里和动作上
            ctk.CTkLabel(foot, text="●", font=font(8), text_color=ACCENT, width=10).pack(
                side="left")
            ctk.CTkLabel(foot, text="未总结", font=font(10), text_color="#C9C5BC").pack(side="left")
            ctk.CTkButton(foot, text="总结这条", width=62, height=22, corner_radius=3,
                          fg_color="transparent", hover_color=CARD_SOFT,
                          text_color=ACCENT, font=font(11, True),
                          command=lambda d=it: self.pick_item(d)).pack(side="right")

    # ---------------- 笔记查看 ----------------
    @staticmethod
    def parse_note(text: str) -> dict:
        out = {"synth": [], "timeline": [], "transcript": [], "frames": [], "meta": [],
               "overview": "", "chapters": [], "points": [], "quotes": [],
               "audience": "", "notes": ""}
        section = ""
        submode = ""
        cur_frame = None
        for raw in text.splitlines():
            line = raw.rstrip()
            if line.startswith("# "):
                continue
            if line.startswith("### "):
                if section == "章节要点":
                    submode = line[4:].strip()
                    continue
                # 其它 section 的 ### 是正文（例如「关键画面」里的时间标题）
            if line.startswith("## "):
                section = line[3:].strip()
                submode = ""
                continue
            if section == "章节要点":
                s = line.strip()
                if not s:
                    continue
                if s.startswith("- **") and submode not in ("核心要点", "金句"):
                    m = re.match(r"-\s*\*\*(\d{1,2}:\d{2})\*\*\s*(.*)", s)
                    if m:
                        title, _, desc = m.group(2).partition("——")
                        out["chapters"].append({"t": m.group(1), "title": title.strip(),
                                                "desc": desc.strip()})
                    continue
                if submode == "核心要点":
                    out["points"].append(s.lstrip("- ").strip())
                    continue
                if submode == "金句":
                    out["quotes"].append(s.lstrip("> ").strip())
                    continue
                if s.startswith(">"):
                    out["notes"] = s.lstrip("> ").strip()
                    continue
                if submode in ("适合谁看", "适合"):
                    out["audience"] = (out["audience"] + s).strip()
                    continue
                if not submode:
                    out["overview"] = (out["overview"] + s).strip()
                continue
            if section in ("看懂这条视频", "一句话结论"):
                if line.strip():
                    out["synth"].append(line.strip())
            elif section == "时间轴":
                if line.startswith("| "):
                    cells = [c.strip() for c in line.strip("|").split("|")]
                    if len(cells) >= 3 and not set(cells[0]) <= {"-", " ", ":"} and cells[0] != "时间":
                        out["timeline"].append(cells[:3])
            elif section == "口播整理":
                if line.startswith("- "):
                    out["transcript"].append(line[2:].strip())
            elif section == "关键画面":
                if line.startswith("### "):
                    cur_frame = {"time": line[4:].strip(), "desc": [], "img": ""}
                    out["frames"].append(cur_frame)
                elif line.startswith("![") and cur_frame is not None:
                    m = line.split("](")
                    if len(m) == 2:
                        cur_frame["img"] = m[1].rstrip(")")
                elif line.strip() and cur_frame is not None:
                    cur_frame["desc"].append(line.strip())
            elif line.startswith("- "):
                out["meta"].append(line[2:].strip())
        return out

    def show_note(self, note_dir: str):
        """两张卡：左边总结，右边详细（时间轴 / 口播 / 画面）。"""
        self._log(f"show_note {note_dir}")
        d = Path(note_dir)
        md = d / "笔记.md"
        try:
            text = md.read_text(encoding="utf-8")
        except Exception:
            text = ""
        data = self.parse_note(text) if text else {"synth": [], "timeline": [], "transcript": [], "frames": [], "meta": []}

        win = ctk.CTkToplevel(self)
        win.title("笔记 · " + d.name.split("_", 1)[-1][:20])
        win.geometry("1080x800+{}+{}".format(self.winfo_rootx() + 40, self.winfo_rooty() + 20))
        win.configure(fg_color=BG)
        try:
            win.iconbitmap(str(ICON))
        except Exception:
            pass
        win.transient(self)
        win.after(50, lambda: (win.lift(), win.focus_force(), win.attributes("-topmost", True)))
        win.after(400, lambda: win.attributes("-topmost", False))

        head = ctk.CTkFrame(win, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(14, 10))
        ctk.CTkLabel(head, text=d.name.split("_", 1)[-1], font=font(15, True), text_color=FG,
                     anchor="w").pack(side="left")
        ctk.CTkButton(head, text="关闭", width=64, height=30, corner_radius=9, fg_color=GHOST,
                      hover_color=GHOST_HOVER, font=font(12), command=win.destroy).pack(side="right")
        ctk.CTkButton(head, text="在文件夹中", width=100, height=30, corner_radius=9, fg_color=GHOST,
                      hover_color=GHOST_HOVER, font=font(12),
                      command=lambda: open_in_explorer(str(d))).pack(side="right", padx=(0, 8))

        body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=(0, 16))

        # 顶部两个小标签页：总结 / 详细
        head_bar = ctk.CTkFrame(body, fg_color="transparent")
        head_bar.pack(fill="x", pady=(0, 10))
        tabs = ctk.CTkSegmentedButton(
            head_bar, values=["总结", "详细"], font=font(13), height=32, corner_radius=9,
            fg_color=CARD, selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
            unselected_color=CARD, unselected_hover_color=GHOST_HOVER, text_color=FG)
        tabs.set("总结")
        tabs.pack(side="left")

        area = ctk.CTkFrame(body, fg_color="transparent")
        area.pack(fill="both", expand=True)

        def clear():
            for w in area.winfo_children():
                w.destroy()

        def show_summary():
            clear()
            card = ctk.CTkFrame(area, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER)
            card.pack(fill="both", expand=True)

            if data.get("chapters") or data.get("points") or data.get("quotes"):
                box = ctk.CTkScrollableFrame(card, fg_color="transparent",
                                             scrollbar_button_color=GHOST,
                                             scrollbar_button_hover_color=GHOST_HOVER)
                box.pack(fill="both", expand=True, padx=24, pady=20)

                def block_title(t: str):
                    ctk.CTkLabel(box, text=t, font=font(12, True), text_color=BLUE,
                                 anchor="w").pack(anchor="w", pady=(18, 6))

                if data.get("overview"):
                    ctk.CTkLabel(box, text=data["overview"], font=font(14), text_color="#e9eef5",
                                 anchor="w", justify="left", wraplength=900).pack(anchor="w")

                if data.get("chapters"):
                    block_title("大纲")
                    for ch in data["chapters"]:
                        row = ctk.CTkFrame(box, fg_color="transparent")
                        row.pack(fill="x", pady=(0, 12))
                        top = ctk.CTkFrame(row, fg_color="transparent")
                        top.pack(fill="x")
                        ctk.CTkLabel(top, text=ch["t"], font=ctk.CTkFont(family="Consolas", size=12),
                                     text_color=BLUE, width=52, anchor="w").pack(side="left")
                        ctk.CTkLabel(top, text=ch["title"], font=font(14, True), text_color=FG,
                                     anchor="w").pack(side="left", padx=(6, 0))
                        if ch.get("desc"):
                            ctk.CTkLabel(row, text=ch["desc"], font=font(13), text_color="#b9c2ce",
                                         anchor="w", justify="left", wraplength=860).pack(
                                anchor="w", padx=(58, 0), pady=(3, 0))

                if data.get("points"):
                    block_title("核心要点")
                    for p in data["points"]:
                        r = ctk.CTkFrame(box, fg_color="transparent")
                        r.pack(fill="x", pady=(0, 6))
                        ctk.CTkLabel(r, text="·", font=font(14, True), text_color=BLUE,
                                     width=12, anchor="w").pack(side="left")
                        ctk.CTkLabel(r, text=p, font=font(13), text_color="#e2e8f0",
                                     anchor="w", justify="left", wraplength=830).pack(
                            side="left", padx=(4, 0))

                if data.get("quotes"):
                    block_title("金句")
                    for q in data["quotes"]:
                        r = ctk.CTkFrame(box, fg_color=CARD_SOFT, corner_radius=8)
                        r.pack(fill="x", pady=(0, 6))
                        ctk.CTkLabel(r, text=q, font=font(13), text_color="#cfd8e3",
                                     anchor="w", justify="left", wraplength=820).pack(
                            anchor="w", padx=14, pady=10)

                if data.get("audience"):
                    block_title("适合谁看")
                    ctk.CTkLabel(box, text=data["audience"], font=font(13), text_color="#b9c2ce",
                                 anchor="w", justify="left", wraplength=860).pack(anchor="w")

                if data.get("notes"):
                    ctk.CTkLabel(box, text=data["notes"], font=font(12), text_color="#8d97a6",
                                 anchor="w", justify="left", wraplength=880).pack(
                        anchor="w", pady=(16, 0))
                self._wheel_to(box)
                return

            if not data["synth"]:
                ctk.CTkLabel(card, text="这篇是旧版笔记，没有总结段。\n重新总结一次就会有了。",
                             font=font(12), text_color=MUTED, anchor="w", justify="left").pack(
                    anchor="nw", padx=22, pady=20)
                return

            wrap = ctk.CTkFrame(card, fg_color="transparent")
            wrap.pack(fill="both", expand=True, padx=(20, 8), pady=(14, 10))
            txt = tk.Text(
                wrap, wrap="word", bd=0, bg=CARD, fg="#e9eef5", highlightthickness=0,
                font=(FONT, 13), padx=6, pady=2, spacing1=4, spacing2=7, spacing3=13,
                insertbackground=CARD, cursor="arrow", selectbackground="#26405f",
            )
            sb = ctk.CTkScrollbar(wrap, command=txt.yview, width=10,
                                  button_color=GHOST, button_hover_color=GHOST_HOVER)
            txt.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            txt.pack(side="left", fill="both", expand=True)

            txt.tag_configure("h", foreground=BLUE, font=(FONT, 13, "bold"), spacing1=16)
            txt.tag_configure("ts", foreground=BLUE)
            txt.tag_configure("body", foreground="#e9eef5", font=(FONT, 13))
            txt.tag_configure("dim", foreground="#8d97a6", font=(FONT, 13))

            heads = ("一句话", "怎么做", "为什么这样做", "没说的前提", "容易踩的坑",
                     "它在回答", "核心内容", "值得记", "存疑")

            def put(s: str, tag: str = "body"):
                """把一段文字写进去，其中的 [mm:ss] 用蓝色。"""
                pos = 0
                for m in re.finditer(r"\[\d{1,2}:\d{2}\]", s):
                    if m.start() > pos:
                        txt.insert("end", s[pos:m.start()], tag)
                    txt.insert("end", m.group(0), ("ts", tag))
                    pos = m.end()
                if pos < len(s):
                    txt.insert("end", s[pos:], tag)

            first = True
            for line in data["synth"]:
                s = line.strip().replace("**", "")
                if not s or s in (".", "。", "-", "·"):
                    continue
                bullet = s.startswith(("- ", "· "))
                if bullet:
                    s = "· " + s[2:] if s.startswith("- ") else s
                head = next((h for h in heads if s.startswith(h)), "")
                if head:
                    rest = s[len(head):].lstrip("：: ")
                    if not first:
                        txt.insert("end", "\n")
                    first = False
                    put(head, "h")
                    if rest:
                        txt.insert("end", "　")
                        put(rest, "body")
                else:
                    if not first and not bullet:
                        txt.insert("end", "\n")
                    put(s, "dim" if bullet else "body")
                txt.insert("end", "\n")
            txt.configure(state="disabled")

        def show_detail():
            clear()
            card = ctk.CTkFrame(area, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER)
            card.pack(fill="both", expand=True)
            top = ctk.CTkFrame(card, fg_color="transparent")
            top.pack(fill="x", padx=16, pady=(14, 8))
            sub = ctk.CTkSegmentedButton(
                top, values=["时间轴", "口播", "画面"], font=font(12), height=30, corner_radius=9,
                fg_color=CARD_SOFT, selected_color=GHOST_HOVER, selected_hover_color=GHOST_HOVER,
                unselected_color=CARD_SOFT, unselected_hover_color=GHOST_HOVER, text_color=FG)
            sub.set("时间轴")
            sub.pack(side="left")
            content = ctk.CTkFrame(card, fg_color="transparent")
            content.pack(fill="both", expand=True, padx=16, pady=(0, 16))

            def sub_clear():
                for w in content.winfo_children():
                    w.destroy()

            def timeline():
                sub_clear()
                if not data["timeline"]:
                    ctk.CTkLabel(content, text="没有时间轴。", font=font(12), text_color=MUTED).pack(anchor="w")
                    return
                frame = ctk.CTkScrollableFrame(content, fg_color="transparent",
                                               scrollbar_button_color=GHOST, scrollbar_button_hover_color=GHOST_HOVER)
                frame.pack(fill="both", expand=True)
                for c, txt in enumerate(("时间", "口播", "画面")):
                    ctk.CTkLabel(frame, text=txt, font=font(11, True), text_color=MUTED,
                                 anchor="w").grid(row=0, column=c, sticky="w", padx=(0, 14))
                for i, row in enumerate(data["timeline"], start=1):
                    ctk.CTkLabel(frame, text=row[0], font=ctk.CTkFont(family="Consolas", size=12),
                                 text_color=ACCENT, anchor="w").grid(row=i, column=0, sticky="nw", padx=(0, 14), pady=4)
                    ctk.CTkLabel(frame, text=row[1] or "（无）", font=font(12), text_color=FG,
                                 anchor="w", justify="left", wraplength=270).grid(row=i, column=1, sticky="nw", padx=(0, 14), pady=4)
                    ctk.CTkLabel(frame, text=row[2], font=font(12), text_color="#a9b2bf",
                                 anchor="w", justify="left", wraplength=340).grid(row=i, column=2, sticky="nw", pady=4)

            def transcript():
                sub_clear()
                if not data["transcript"]:
                    ctk.CTkLabel(content, text="这条视频没有口播。", font=font(12), text_color=MUTED).pack(anchor="w")
                    return
                frame = ctk.CTkScrollableFrame(content, fg_color="transparent",
                                               scrollbar_button_color=GHOST, scrollbar_button_hover_color=GHOST_HOVER)
                frame.pack(fill="both", expand=True)
                for line in data["transcript"]:
                    _, _, rest = line.partition("**")
                    tpart, _, body_txt = rest.partition("**")
                    ctk.CTkLabel(frame, text=tpart.strip(), font=ctk.CTkFont(family="Consolas", size=12),
                                 text_color=ACCENT, anchor="w").pack(anchor="w", pady=(8, 0))
                    ctk.CTkLabel(frame, text=body_txt.strip(), font=font(12), text_color="#d6dbe3",
                                 anchor="w", justify="left", wraplength=760).pack(anchor="w", pady=(0, 2))

            def frames():
                sub_clear()
                if not data["frames"]:
                    ctk.CTkLabel(content, text="没有关键帧。", font=font(12), text_color=MUTED).pack(anchor="w")
                    return
                frame = ctk.CTkScrollableFrame(content, fg_color="transparent",
                                               scrollbar_button_color=GHOST, scrollbar_button_hover_color=GHOST_HOVER)
                frame.pack(fill="both", expand=True)
                for fr in data["frames"]:
                    img_path = d / fr["img"] if fr["img"] else None
                    ctk.CTkLabel(frame, text=fr["time"], font=ctk.CTkFont(family="Consolas", size=12),
                                 text_color=ACCENT, anchor="w").pack(anchor="w", pady=(8, 2))
                    if img_path and img_path.exists():
                        try:
                            im = Image.open(img_path)
                            w = 560
                            h = int(im.height * w / im.width)
                            ctk.CTkLabel(frame, text="", image=ctk.CTkImage(im, size=(w, h))).pack(anchor="w")
                        except Exception:
                            pass
                    if fr["desc"]:
                        ctk.CTkLabel(frame, text="\n".join(fr["desc"]), font=font(12), text_color="#cfd6df",
                                     anchor="w", justify="left", wraplength=760).pack(anchor="w", pady=(4, 6))

            def switch(v):
                {"时间轴": timeline, "口播": transcript, "画面": frames}[v]()
                for ch in content.winfo_children():
                    if hasattr(ch, "_parent_canvas"):
                        self._wheel_to(ch)

            sub.configure(command=switch)
            switch("时间轴")

        tabs.configure(command=lambda v: show_summary() if v == "总结" else show_detail())
        show_summary()

    def pick_item(self, it: dict, auto_start: bool = False):
        self.tabs.set("手动处理")
        self.show_tab("手动处理")  # 先建页面，再往里写
        self.target.delete(0, "end")
        self.target.insert(0, it.get("url", ""))
        self.current_id = it.get("id", "")
        self.tabs.set("手动处理")
        self.show_tab("手动处理")
        if auto_start:
            self.status.configure(text="重新总结中…", text_color=MUTED)
            self.start()
        else:
            self.status.configure(text="已选中，点「开始处理」", text_color=MUTED)

    # ---------------- 批量 ----------------
    def toggle_select(self, it: dict, on: bool):
        vid = str(it.get("id") or "")
        if on:
            self.selected.add(vid)
        else:
            self.selected.discard(vid)
        self.update_batch_button()

    def update_batch_button(self):
        n = sum(1 for i in self.items if str(i.get("id")) in self.selected)
        self.batch_btn.configure(
            text=f"批量总结 ({n})",
            state="normal" if (n and not self.batch_running) else "disabled",
        )
        pending = {str(i.get("id")) for i in self.items if not i.get("note")}
        all_ids = {str(i.get("id")) for i in self.items}
        busy = self.batch_running
        try:
            self.select_all_btn.configure(
                text="取消全选" if (all_ids and all_ids <= self.selected) else "全选",
                state="normal" if not busy else "disabled")
            self.select_pending_btn.configure(
                text="取消未总结" if (pending and pending <= self.selected) else "全选未总结",
                state="normal" if not busy else "disabled")
        except Exception:
            pass

    def toggle_select_all_items(self):
        all_ids = {str(i.get("id")) for i in self.items}
        self.selected = set() if (all_ids and all_ids <= self.selected) else all_ids
        self._apply_selection()

    def toggle_select_pending(self):
        pending = {str(i.get("id")) for i in self.items if not i.get("note")}
        if pending and pending <= self.selected:
            self.selected -= pending
        else:
            self.selected |= pending
        self._apply_selection()

    def _apply_selection(self):
        """只改变勾选框状态，不重建卡片（重建会闪屏）。"""
        for vid, var in self.check_vars.items():
            try:
                var.set(vid in self.selected)
            except Exception:
                pass
        self.update_batch_button()

    def start_batch(self):
        if self.batch_running:
            return
        items = [i for i in self.items if str(i.get("id")) in self.selected]
        if not items:
            return
        self.queue = list(items)
        self.queue_current = None
        self._batch_total = len(items)
        self._batch_done = 0
        self.batch_stop = False
        self.batch_running = True
        self.batch_btn.configure(state="disabled")
        self.select_all_btn.configure(state="disabled")
        self.select_pending_btn.configure(state="disabled")
        self.refresh_btn.configure(state="disabled")
        self.status_btn.configure(state="disabled")
        self.start_btn_batch_state(False)
        before_widget = getattr(self.grid, "_parent_frame", self.grid)
        self.progress_bar.pack(fill="x", pady=(0, 10), before=before_widget)
        self.pbar.set(0)
        self.plabel.configure(text=f"准备开始 · 共 {len(items)} 条")
        try:
            self.batch_panel.pack(fill="x", pady=(0, 12), before=self.work_card)
        except Exception:
            pass
        self.bp_bar.set(0)
        self.bp_bar2.set(0)
        self.bp_current.configure(text="等待开始…")
        self.bp_note.configure(text="")
        self.render_queue()
        self._log(f"batch start {len(items)}")
        threading.Thread(target=self._batch_worker, daemon=True).start()

    def _queue_thumb(self, it: dict, w: int = 96):
        f = it.get("cover_file") or ""
        if not f:
            return None
        try:
            from PIL import ImageOps

            size = (w, max(30, int(w * 9 / 16)))
            im = ImageOps.fit(Image.open(f).convert("RGB"), size, Image.LANCZOS)
            thumb = ctk.CTkImage(im, size=size)
            self._thumbs.append(thumb)  # 防止被回收
            return thumb
        except Exception:
            return None

    def set_current_item(self, it: dict | None, text: str):
        if it is not None:
            thumb = self._queue_thumb(it, 112)
            if thumb:
                self.bp_cur_img.configure(image=thumb, text="")
            else:
                self.bp_cur_img.configure(image=None, text="无封面", text_color=MUTED, font=font(10))
        self.bp_current.configure(text=text)

    def render_queue(self):
        for w in self.queue_box.winfo_children():
            w.destroy()
        if not self.queue:
            ctk.CTkLabel(self.queue_box, text="队列已空", font=font(12), text_color=MUTED).pack(
                anchor="w", padx=8, pady=8)
            self.bp_count.configure(text="")
            return
        self.bp_count.configure(text=f"{len(self.queue)} 条待处理")
        self._queue_rows = []
        for i, it in enumerate(self.queue):
            row = ctk.CTkFrame(self.queue_box, fg_color="transparent", height=62)
            row.pack(fill="x", pady=3)
            row.pack_propagate(False)
            thumb = self._queue_thumb(it, 96)
            if thumb:
                thumb_lbl = ctk.CTkLabel(row, text="", image=thumb, width=96)
            else:
                thumb_lbl = ctk.CTkLabel(row, text="无", width=96, font=font(10), text_color=MUTED)
            thumb_lbl.pack(side="left")
            num_lbl = ctk.CTkLabel(row, text=str(i + 1), width=18,
                                   font=ctk.CTkFont(family="Consolas", size=11),
                                   text_color=MUTED, anchor="w")
            num_lbl.pack(side="left", padx=(8, 4))
            title_lbl = ctk.CTkLabel(row, text=(it.get("title") or it.get("id") or "")[:40],
                                     font=font(12), text_color=FG, anchor="w", justify="left",
                                     wraplength=520)
            title_lbl.pack(side="left", padx=(0, 8))
            for txt, cmd in (("删除", lambda x=it: self.queue_remove(x)),
                             ("上移", lambda x=it: self.queue_up(x)),
                             ("置顶", lambda x=it: self.queue_top(x))):
                ctk.CTkButton(row, text=txt, width=44, height=22, corner_radius=6,
                              fg_color=GHOST, hover_color=GHOST_HOVER, font=font(11),
                              command=cmd).pack(side="right", padx=2)
            self._queue_rows.append(row)
            for w in (row, thumb_lbl, num_lbl, title_lbl):  # 长按这些地方都能拖
                w.bind("<ButtonPress-1>", lambda e, i=i: self._queue_press(e, i))
                w.bind("<B1-Motion>", self._queue_motion)
                w.bind("<ButtonRelease-1>", self._queue_release)

    def _queue_press(self, event, idx: int):
        self._drag = {"from": idx, "active": False, "target": idx}
        if self._drag_timer:
            self.after_cancel(self._drag_timer)
        self._drag_timer = self.after(300, lambda: self._drag_activate(idx))

    def _drag_activate(self, idx: int):
        d = getattr(self, "_drag", None)
        if d and d.get("from") == idx and not d.get("active"):
            d["active"] = True
            self.bp_count.configure(text="松手放下")

    def _queue_motion(self, event):
        d = getattr(self, "_drag", None)
        if not d or not d.get("active"):
            return
        target = len(self.queue)
        for i, w in enumerate(self._queue_rows):
            try:
                top, h = w.winfo_rooty(), w.winfo_height()
            except Exception:
                continue
            if event.y_root < top + h / 2:
                target = i
                break
        d["target"] = min(target, len(self.queue) - 1)
        self.bp_count.configure(text=f"放到第 {d['target'] + 1} 位")

    def _queue_release(self, event):
        if self._drag_timer:
            self.after_cancel(self._drag_timer)
            self._drag_timer = None
        d, self._drag = getattr(self, "_drag", None), None
        if not d or not d.get("active"):
            self.bp_count.configure(text=f"{len(self.queue)} 条待处理")
            return
        src, dst = d["from"], d["target"]
        if src != dst and 0 <= src < len(self.queue):
            item = self.queue.pop(src)
            if dst > src:
                dst -= 1
            self.queue.insert(max(0, min(dst, len(self.queue))), item)
        self.render_queue()

    def queue_remove(self, it: dict):
        if it in self.queue:
            self.queue.remove(it)
        self.render_queue()
        self._update_overall()

    def queue_up(self, it: dict):
        if it in self.queue:
            i = self.queue.index(it)
            if i > 0:
                self.queue[i - 1], self.queue[i] = self.queue[i], self.queue[i - 1]
        self.render_queue()

    def queue_top(self, it: dict):
        if it in self.queue:
            self.queue.remove(it)
            self.queue.insert(0, it)
        self.render_queue()

    def _update_overall(self):
        if not self.batch_running:
            return
        done = self._batch_done
        frac = done / max(self._batch_total, 1)
        self.bp_bar2.set(frac)
        self.bp_note.configure(text=f"整批进度 {done}/{self._batch_total}")

    def start_btn_batch_state(self, on: bool):
        try:
            self.go.configure(state="normal" if on else "disabled")
        except Exception:
            pass

    def _batch_status(self, idx: int, title: str, done: int, pct: int = 0):
        total = self._batch_total or 1
        self.plabel.configure(text=f"第 {idx}/{total} 条 · 已完成 {done} · {pct}% · {title[:24]}")
        self.pbar.set(((idx - 1) + pct / 100) / total)
        self.bp_bar.set(pct / 100)
        self._update_overall()

    @staticmethod
    def _line_pct(line: str, stage: int, frac: float):
        m = re.search(r"\[(\d)/5\]", line)
        if m:
            stage = int(m.group(1))
        f = re.search(r"(\d+)/(\d+) @", line)
        if f and int(f.group(2)):
            frac = min(1.0, int(f.group(1)) / int(f.group(2)))
        pct = {1: 12, 2: 25, 3: 35}.get(stage, 0)
        if stage >= 4:
            pct = 40 + int(55 * frac)
        if stage >= 5:
            pct = 97
        return stage, frac, pct

    def _batch_worker(self):
        done = 0
        idx = 0
        ngl = {"全 GPU": "99", "混跑 20 层": "20", "混跑 10 层": "10", "全内存": "0"}.get(self.ngl.get(), "99")
        while self.queue and not self.batch_stop:
            it = self.queue.pop(0)      # 立刻从待处理里摘掉，避免和「正在处理」重复
            idx += 1
            self.queue_current = it
            title = it.get("title") or it.get("id") or ""
            self.after(0, self.render_queue)
            self.after(0, lambda x=it: self.set_current_item(x, f"正在处理：{(x.get('title') or '')[:70]}"))
            self.after(0, lambda i=idx, d=done, ti=title: self._batch_status(i, ti, d, 0))
            stage, frac = 0, 0.0
            cmd = pipeline_cmd(it.get("url", ""), [
                "--max-frames", self.frames.get(), "--ngl", ngl,
                "--style", self.style_menu.get(), "--extra", self.extra_entry.get().strip()])
            ok = False
            try:
                self.batch_proc = subprocess.Popen(
                    cmd, cwd=str(HERE), env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=0x08000000)
                assert self.batch_proc.stdout is not None
                last_pct = -1
                for line in self.batch_proc.stdout:
                    stage, frac, pct = self._line_pct(line, stage, frac)
                    self.after(0, lambda l=line: self.update_stage(l))
                    if pct != last_pct:
                        last_pct = pct
                        self.after(0, lambda i=idx, d=done, ti=title, p=pct:
                                   self._batch_status(i, ti, d, p))
                    if self.batch_stop:
                        break
                if self.batch_stop and self.batch_proc.poll() is None:
                    subprocess.run(["taskkill", "/PID", str(self.batch_proc.pid), "/T", "/F"],
                                   capture_output=True)
                self.batch_proc.wait()
                ok = self.batch_proc.returncode == 0
            except Exception as exc:
                self._log(f"batch item error {exc}")
            self.batch_proc = None
            self.queue_current = None
            if ok:
                done += 1
                self._batch_done = done
            self.after(0, self.render_queue)
        self.after(0, lambda d=done: self._batch_finished(d))

    def _batch_finished(self, done: int):
        total = self._batch_total or 1
        left = len(self.queue)
        self.batch_running = False
        self.batch_btn.configure(state="normal")
        self.select_all_btn.configure(state="normal")
        self.select_pending_btn.configure(state="normal")
        self.refresh_btn.configure(state="normal")
        self.status_btn.configure(state="normal")
        self.start_btn_batch_state(True)
        self.pbar.set((done + (total - done - left)) / total if total else 0)
        stopped = self.batch_stop
        self.plabel.configure(
            text=(f"已停止 · 完成 {done}/{total}（已完成的不受影响）" if stopped else f"完成 {done}/{total}"))
        self.bp_current.configure(
            text=(f"已停止 · 完成 {done}/{total}" + (f"，还剩 {left} 条在队列" if left else "")
                  if stopped else f"全部完成 · {done}/{total}"))
        self.bp_bar2.set(done / total)
        self.bp_note.configure(
            text=("已停止，已完成的笔记都保留着；队列里剩下的还在" if stopped else "整批处理完毕"))
        if stopped:
            # 被强制结束时，清掉可能残留的视觉模型进程
            subprocess.run(["taskkill", "/IM", "llama-server.exe", "/F"], capture_output=True)
        self.refresh_status()
        self._log(f"batch finished done={done} total={total} stopped={stopped} left={left}")

    def stop_batch(self):
        self.batch_stop = True
        self.plabel.configure(text="正在停止…")
        proc = self.batch_proc
        if proc and proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)

    # ---------------- 手动处理 ----------------
    def _build_work(self):
        self.work = ctk.CTkFrame(self, fg_color="transparent")

        # 批量队列面板（默认隐藏，批量开始后插到最上面）
        self.batch_panel = ctk.CTkFrame(self.work, fg_color=CARD, corner_radius=16,
                                        border_width=1, border_color=BORDER)
        top = ctk.CTkFrame(self.batch_panel, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(14, 6))
        ctk.CTkLabel(top, text="批量队列", font=font(13, True), text_color=ACCENT,
                     anchor="w").pack(side="left")
        self.bp_count = ctk.CTkLabel(top, text="", font=font(11), text_color=MUTED, anchor="w")
        self.bp_count.pack(side="left", padx=10)
        ctk.CTkButton(top, text="停止批量", width=92, height=28, corner_radius=8,
                      fg_color=GHOST, hover_color=GHOST_HOVER, font=font(12),
                      command=self.stop_batch).pack(side="right")

        cur = ctk.CTkFrame(self.batch_panel, fg_color="transparent")
        cur.pack(fill="x", padx=18, pady=(2, 0))
        self.bp_cur_img = ctk.CTkLabel(cur, text="", width=112, height=63)
        self.bp_cur_img.pack(side="left")
        self.bp_current = ctk.CTkLabel(cur, text="等待开始…", font=font(12),
                                       text_color=FG, anchor="w", justify="left", wraplength=760)
        self.bp_current.pack(side="left", padx=(10, 0), fill="x", expand=True)
        self.bp_bar = ctk.CTkProgressBar(self.batch_panel, height=5, corner_radius=2,
                                         fg_color=CARD_SOFT, progress_color=ACCENT)
        self.bp_bar.set(0)
        self.bp_bar.pack(fill="x", padx=18, pady=(6, 8))

        ctk.CTkLabel(self.batch_panel, text="待处理（可调顺序、可删）", font=font(11),
                     text_color=MUTED, anchor="w").pack(anchor="w", padx=18)
        self.queue_box = ctk.CTkScrollableFrame(self.batch_panel, fg_color=CARD_SOFT, corner_radius=10,
                                                height=240,
                                                scrollbar_button_color=GHOST,
                                                scrollbar_button_hover_color=GHOST_HOVER)
        self.queue_box.pack(fill="x", padx=18, pady=(4, 10))

        self.bp_bar2 = ctk.CTkProgressBar(self.batch_panel, height=5, corner_radius=3,
                                          fg_color=CARD_SOFT, progress_color=ACCENT)
        self.bp_bar2.set(0)
        self.bp_bar2.pack(fill="x", padx=18, pady=(0, 10))
        self.bp_note = ctk.CTkLabel(self.batch_panel, text="", font=font(11), text_color=MUTED,
                                    anchor="w")
        self.bp_note.pack(anchor="w", padx=18, pady=(0, 12))

        card = ctk.CTkFrame(self.work, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER)
        card.pack(fill="x")
        self.work_card = card
        ctk.CTkLabel(card, text="视频来源", font=font(12), text_color=MUTED, anchor="w").pack(
            anchor="w", padx=18, pady=(14, 6))
        self.target = ctk.CTkEntry(
            card, height=42, corner_radius=10, font=font(13), fg_color=CARD_SOFT,
            border_color=BORDER, border_width=1,
            placeholder_text="粘贴抖音链接，或本地视频路径（D:\\video.mp4）",
        )
        self.target.pack(fill="x", padx=18)

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(10, 14))
        ctk.CTkLabel(row, text="抽帧", font=font(12), text_color=MUTED).pack(side="left", padx=(0, 6))
        self.frames = ctk.CTkOptionMenu(
            row, values=["8", "16", "24"], width=80, height=32, corner_radius=9, font=font(12),
            fg_color=CARD_SOFT, button_color=CARD_SOFT, button_hover_color=GHOST_HOVER,
            dropdown_fg_color=CARD_SOFT, dropdown_hover_color=GHOST_HOVER, text_color=FG)
        self.frames.set("8")
        self.frames.pack(side="left", padx=(0, 14))
        ctk.CTkLabel(row, text="占用", font=font(12), text_color=MUTED).pack(side="left", padx=(0, 6))
        self.ngl = ctk.CTkOptionMenu(
            row, values=["全 GPU", "混跑 20 层", "混跑 10 层", "全内存"], width=124, height=32,
            corner_radius=9, font=font(12),
            fg_color=CARD_SOFT, button_color=CARD_SOFT, button_hover_color=GHOST_HOVER,
            dropdown_fg_color=CARD_SOFT, dropdown_hover_color=GHOST_HOVER, text_color=FG)
        self.ngl.set("全 GPU")
        self.ngl.pack(side="left", padx=(0, 18))
        ctk.CTkLabel(row, text="风格", font=font(12), text_color=MUTED).pack(side="left", padx=(0, 6))
        self.style_menu = ctk.CTkOptionMenu(
            row, values=["深度解析", "教程", "精简", "会议纪要"], width=110, height=32,
            corner_radius=9, font=font(12),
            fg_color=CARD_SOFT, button_color=CARD_SOFT, button_hover_color=GHOST_HOVER,
            dropdown_fg_color=CARD_SOFT, dropdown_hover_color=GHOST_HOVER, text_color=FG)
        self.style_menu.set("深度解析")
        self.style_menu.pack(side="left", padx=(0, 14))
        self.stop_btn = ctk.CTkButton(row, text="停止", width=72, height=36, corner_radius=10,
                                      fg_color=GHOST, hover_color=GHOST_HOVER, font=font(13),
                                      command=self.stop, state="disabled")
        self.stop_btn.pack(side="right", padx=(8, 0))
        self.go = ctk.CTkButton(row, text="开始处理", width=126, height=36, corner_radius=10,
                                fg_color=ACCENT, hover_color=ACCENT_HOVER, font=font(13, True),
                                command=self.start)
        self.go.pack(side="right")

        extra_row = ctk.CTkFrame(card, fg_color="transparent")
        extra_row.pack(fill="x", padx=18, pady=(0, 14))
        ctk.CTkLabel(extra_row, text="附加要求", font=font(12), text_color=MUTED).pack(
            side="left", padx=(0, 8))
        self.extra_entry = ctk.CTkEntry(
            extra_row, height=34, corner_radius=9, font=font(12), fg_color=CARD_SOFT,
            border_color=BORDER, border_width=1,
            placeholder_text="可选，比如：重点讲代码怎么写 / 只记和我工作相关的部分")
        self.extra_entry.pack(side="left", fill="x", expand=True)

        body = ctk.CTkFrame(self.work, fg_color="transparent")
        body.pack(fill="both", expand=True, pady=(12, 0))

        side = ctk.CTkFrame(body, fg_color=CARD, corner_radius=16, border_width=1,
                            border_color=BORDER, width=250)
        side.pack(side="left", fill="y", padx=(0, 12))
        side.pack_propagate(False)
        ctk.CTkLabel(side, text="处理进度", font=font(12), text_color=MUTED, anchor="w").pack(
            anchor="w", padx=18, pady=(14, 8))
        for name in STAGES:
            lbl = ctk.CTkLabel(side, text=f"○  {name}", font=font(13), text_color=MUTED, anchor="w")
            lbl.pack(anchor="w", padx=18, pady=2)
            self.stage_labels.append(lbl)
        self.bar = ctk.CTkProgressBar(side, height=6, corner_radius=3, fg_color=CARD_SOFT, progress_color=ACCENT)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=18, pady=(12, 6))
        self.status = ctk.CTkLabel(side, text="就绪", font=font(12), text_color=MUTED,
                                   anchor="w", wraplength=214, justify="left")
        self.status.pack(anchor="w", padx=18, pady=(0, 12))

        right = ctk.CTkFrame(body, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER)
        right.pack(side="left", fill="both", expand=True)
        ctk.CTkLabel(right, text="运行日志", font=font(12), text_color=MUTED, anchor="w").pack(
            anchor="w", padx=18, pady=(14, 6))
        self.log = ctk.CTkTextbox(right, fg_color=CARD_SOFT, corner_radius=12, border_width=0,
                                  font=ctk.CTkFont(family="Consolas", size=12), text_color="#c6ccd6", wrap="word")
        self.log.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        self.log.insert("1.0", "从「收藏库」选一条，或直接粘贴链接。\n")
        self.log.configure(state="disabled")

        foot = ctk.CTkFrame(self.work, fg_color="transparent")
        foot.pack(fill="x", pady=(10, 0))
        self.open_btn = ctk.CTkButton(foot, text="打开笔记", width=116, height=34, corner_radius=10,
                                      fg_color=GHOST, hover_color=GHOST_HOVER, font=font(13),
                                      command=self.open_note, state="disabled")
        self.open_btn.pack(side="left")
        self.elapsed = ctk.CTkLabel(foot, text="", font=font(12), text_color=MUTED)
        self.elapsed.pack(side="right")

    # ---------------- 登录 ----------------
    def refresh_login_async(self):
        self.pill.set_busy("检查中…")
        threading.Thread(target=self._refresh_login, daemon=True).start()

    def _refresh_login(self):
        try:
            info = dy_login.status()
        except Exception as exc:
            info = {"logged_in": False, "error": f"{type(exc).__name__}: {exc}"}
        self.after(0, lambda: self.pill.set_result(info))

    def login_async(self):
        self.pill.set_busy("等待扫码…")
        threading.Thread(target=self._do_login, daemon=True).start()

    def switch_account_async(self):
        self.pill.set_busy("正在退出当前账号…")
        threading.Thread(target=self._do_switch, daemon=True).start()

    def _do_switch(self):
        try:
            dy_login.logout()
        except Exception:
            pass
        self.after(0, self._clear_library, "已退出，扫码登录另一个账号")
        self.after(0, self.pill.set_busy, "等待扫码…")
        self._do_login()

    def _clear_library(self, hint: str = ""):
        """切换账号时把上一个账号的收藏清干净，避免串号。"""
        self.items = []
        self.selected = set()
        self.current_id = ""
        try:
            fav.CACHE.unlink(missing_ok=True)
        except Exception:
            pass
        self.render_cards()
        if hint:
            self.lib_info.configure(text=hint)

    def _do_login(self):
        try:
            ok = dy_login.login()
        except Exception:
            ok = False
        if ok:
            info = dy_login.status()
            self.after(0, lambda: self.pill.set_result(info))
        else:
            self.after(0, lambda: self.pill.set_result({"logged_in": False}))

    # ---------------- 日志 ----------------
    def _log(self, msg: str) -> None:
        try:
            _paths.APP_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(_paths.APP_LOG, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        except Exception:
            pass

    def report_callback_exception(self, exc, val, tb):
        import traceback

        self._log("EXC " + "".join(traceback.format_exception(exc, val, tb)))

    def write(self, line: str):
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def drain(self):
        try:
            while True:
                line = self.q.get_nowait()
                if line.startswith("__DONE__"):
                    self.finish(int(line.split(":")[1]))
                    continue
                self.write(line)
                self.update_stage(line)
        except queue.Empty:
            pass
        if self.started_at and self.proc and self.proc.poll() is None:
            self.elapsed.configure(text=f"{int(time.time() - self.started_at)}s")
        self.after(120, self.drain)

    def update_stage(self, line: str):
        idx = None
        for hint, stage in STAGE_HINTS:
            if hint in line:
                idx = max(idx or 0, stage)
        if idx is None:
            return
        for i, lbl in enumerate(self.stage_labels):
            if i < idx:
                lbl.configure(text=f"●  {STAGES[i]}", text_color=MUTED)
            elif i == idx:
                lbl.configure(text=f"◉  {STAGES[i]}", text_color=ACCENT)
            else:
                lbl.configure(text=f"○  {STAGES[i]}", text_color=MUTED)
        self.bar.set(min(1.0, (idx + 0.4) / len(STAGES)))

    def start(self):
        if self.proc and self.proc.poll() is None:
            self.status.configure(text="已经在跑一条了，先点「停止」", text_color=DANGER)
            return
        if self.batch_running:
            self.status.configure(text="批量任务进行中，先停止批量", text_color=DANGER)
            return
        target = self.target.get().strip().strip('"')
        if not target:
            self.status.configure(text="先选一条或填链接", text_color=DANGER)
            return
        ngl = {"全 GPU": "99", "混跑 20 层": "20", "混跑 10 层": "10", "全内存": "0"}[self.ngl.get()]
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.write(f"占用：{self.ngl.get()}（-ngl {ngl}）")
        self.note = ""
        self.open_btn.configure(state="disabled")
        self.go.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.status.configure(text="运行中…", text_color=MUTED)
        self.bar.set(0)
        for i, lbl in enumerate(self.stage_labels):
            lbl.configure(text=f"○  {STAGES[i]}", text_color=MUTED)
        self.started_at = time.time()
        self.write(f"目标：{target}")

        cmd = pipeline_cmd(target, ["--max-frames", self.frames.get(), "--ngl", ngl,
                                    "--style", self.style_menu.get(),
                                    "--extra", self.extra_entry.get().strip()])
        threading.Thread(target=self.run_job, args=(cmd,), daemon=True).start()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
            self.write("已停止。")

    def run_job(self, cmd):
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=str(HERE), env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=0x08000000)
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                s = line.rstrip()
                self.q.put(s)
                if s.endswith("笔记.md"):
                    self.note = s.strip()
            code = self.proc.wait()
        except Exception as exc:
            self.q.put(f"启动失败：{type(exc).__name__}: {exc}")
            code = -1
        self.q.put(f"__DONE__:{code}")

    def finish(self, code: int):
        self.go.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        if code == 0 and self.note:
            self.bar.set(1.0)
            for i, lbl in enumerate(self.stage_labels):
                lbl.configure(text=f"●  {STAGES[i]}", text_color=MUTED)
            self.status.configure(text=f"完成 · {int(time.time() - self.started_at)}s", text_color=ACCENT)
            self.open_btn.configure(state="normal")
            if self.current_id:
                for it in self.items:
                    if it.get("id") == self.current_id:
                        it["note"] = fav.find_note(self.current_id)
                self.render_cards()
        else:
            self.status.configure(text=f"失败（退出码 {code}）", text_color=DANGER)

    def open_note(self):
        if not self.note:
            return
        p = Path(self.note)
        target = p.parent if p.is_file() else p
        if OUT_ROOT in target.parents or target == OUT_ROOT:
            self.show_note(str(target))


def run_gui() -> int:
    """单实例启动（打包后由 dyvid_app.py 调用）。"""
    import ctypes

    kernel32 = ctypes.windll.kernel32
    # 必须先把 last error 清零：PyInstaller 启动时建临时目录会留下 183，
    # 不清零的话每个新进程都会误判成「已有实例」直接退出。
    kernel32.SetLastError(0)
    _mutex = kernel32.CreateMutexW(None, False, "dyvid_app_singleton")
    already = kernel32.GetLastError() == 183
    if already:
        return 0
    App().mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(run_gui())
