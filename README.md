# dyvid · 抖音收藏 → 结构化视频笔记

把抖音收藏夹里的视频，批量变成带时间轴、章节大纲、核心要点、金句的可读笔记。
**全程跑在自己的机器上**：视频下载、语音转写、逐帧看画面都在本地；只有「把素材读懂、写成笔记」这一步可以选云端 API。

![收藏库](docs/ui-library.png)

## 下载即用（Windows）

从 [Releases](../../releases) 下载 `dyvid-windows-x64.zip`，解压到任意目录，双击 `dyvid.exe`。

不需要装 Python，也不带模型（首次启动在设置里下，或指向已有的 `.gguf`）。
外置依赖只有一个：**ffmpeg** 要在 PATH 里。

## 它做什么

```
抖音收藏夹 ──► 下载视频 ──► 语音转写 ──► 逐帧看图 ──► 生成笔记
                                    │
                           抖音官方章节要点（有就直接用，省 2 分钟）
```

产出的笔记长这样（`data/notes/<日期>_<标题>/笔记.md`）：

```
## 章节要点
<2~3 句总述>

### 大纲
- 00:07  DSH Market —— 一万三千多款插件的市场，按需选装。

### 核心要点
- DSH Context 显示十几轮对话只花了五毛三，因为 98% 走了缓存。

### 金句
> 「先用它干活 缺什么 补什么」[00:16]

### 适合谁看
刚装完、只有一个对话框、想把它配成完整工作台的人。
```

## 三种模型后端，界面里都能选

| 环节 | 可选 | 说明 |
|---|---|---|
| **看画面**（逐帧理解） | 本地模型 / 多模态 API | 本地免费、需要显卡；云端免显卡、按量计费 |
| **写笔记**（生成笔记） | 云端 API / 本地模型 | 云端（如 DeepSeek）质量更好；本地不花钱 |

![设置](docs/ui-settings.png)

本地模型是下拉直接选的，选中会显示「需要多少显存/内存、有什么优点」，没下过的一键下载到 `data/models/`：

| 类型 | 可选 | 最高要求 |
|---|---|---|
| 视频模型 | Qwen2.5-VL 3B / 7B(Q4) / 7B(Q8) / 32B | 24G 显存 / 32G 内存 |
| 文本模型 | Qwen3 4B / 8B / 14B / 30B-A3B / 32B、Qwen2.5 14B | 24G 显存 / 32G 内存 |

## 第一次用

1. 双击 `dyvid.exe` → 右上角「**登录**」→ 扫码
2. 右上角「**设置**」：看画面 / 写笔记各选一种后端
   - 选本地：下拉挑模型 → 点「下载」（或「选择本地文件…」指到已有的 gguf）
   - 选云端：填 API 地址、模型名、Key（OpenAI 兼容）
   - 还会问你 `llama-server.exe` 在哪（装了 llama.cpp 就选一下）
3. 回「收藏库」→ 点「总结这条」或勾选多条批量总结
4. 跑完点「打开」，笔记分「总结 / 详细」两页

## 前置依赖

1. **ffmpeg**：必须在 PATH 里，`ffmpeg -version` 能跑通
2. **浏览器**：Playwright 用系统 Edge，Windows 自带
3. **本地看画面**（可选）：`llama-server.exe` + 视觉模型（界面里下）
4. **一次抖音登录**：扫码即可，登录态存在本地 profile 里

## 仓库结构

```
app.py           图形界面（CustomTkinter）：收藏库、批量队列、设置、笔记窗口
dyvid.py         流水线：下载 → 转写 → 抽帧 → 看图 → 总结 → 写笔记
dyvid_app.py     打包入口：--pipeline 跑流水线，否则开界面
favorites.py     抓收藏夹列表与封面
login.py         扫码登录 / 状态检查 / 换账号
localmodels.py   推荐模型清单与下载（hf-mirror，多线程分段）
paths.py         所有路径的唯一来源（源码模式 vs 打包模式）
pwlock.py        浏览器 profile 的跨进程锁
dyvid.spec       PyInstaller 配置
pack.ps1         本地一键打包
```

## 常见问题

**没有显卡能用吗？**
能。设置里把「看画面」和「写笔记」都切成云端 API，本地只需要 ffmpeg 和网络。

**登录过期了怎么办？**
收藏库读不到东西时，右上角点「登录」重新扫码；想换号点「换账号」，会先清掉本地登录态再扫码。

**模型下到哪、能换位置吗？**
默认 `data/models/`。已有模型就点「选择本地文件…」指到那个 `.gguf`，路径会记到 `config.json` 的 `local` 段。

**笔记存哪？**
打包版在 `data/notes/`，源码版在仓库同级的 `视频笔记/`。想换目录在 `config.json` 里写 `paths.notes_dir`。

**为什么同一条视频第二次几乎秒出？**
视频、转写、关键帧、画面描述都缓存在 `data/work/cache/<视频id>/`；只有改「抽帧数量」才会失效重跑。

**抖音改版抓不到怎么办？**
`favorites.py` 里的选择器要跟着改；这类失效只能等上游页面稳定后再修。

## 源码运行

```bash
git clone <this-repo> dyvid && cd dyvid
pip install -r requirements.txt
cp config.example.json config.json
python app.py            # 或双击 run.cmd
```

打发布包：`powershell -ExecutionPolicy Bypass -File pack.ps1`（产物在 `dist/`）。
推 tag 会自动触发 GitHub Actions 构建并附到 Release。

## 配置说明

`config.json`（不存在时按默认值跑）：

```json
{
  "vision":  { "mode": "local", "api_base": "...", "api_model": "...", "api_key_file": "data/vision_key.txt" },
  "summary": { "mode": "api",   "api_base": "...", "api_model": "...", "api_key_file": "data/api_key.txt" },
  "local":   { "model": "data/models/Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
               "mmproj": "data/models/mmproj-Qwen2.5-VL-7B-Instruct-Q8_0.gguf",
               "llama_server": "C:/llama/llama-server.exe" },
  "paths":   { "notes_dir": "D:/视频笔记", "data_dir": "D:/dyvid-data" }
}
```

- `mode` 只能是 `local` / `api`
- `local` 段由界面「选择…」自动写入，一般不用手改
- 所有路径都能用 `paths` 覆盖，默认见 `paths.py`
- API Key 也可以放环境变量 `DYVID_API_KEY`（优先级更高）

## 速度参考（本机实测，RX 6800）

| 场景 | 耗时 |
|---|---|
| 抖音有官方章节要点 | ~9 秒（跳过下载/转写/看图） |
| 同一条重做（命中缓存） | ~6 秒 |
| 新视频完整流程（2 分钟视频，8 帧） | 2~3 分钟 |

缓存在 `data/work/cache/<视频id>/`，换「抽帧」数会自动失效重跑。

## 已知限制

- **需要登录态**：收藏夹和播放地址都依赖抖音登录，登录过期要重新扫码
- **本地看画面需要显卡**：7B 视觉模型建议 8G 显存以上；没有就用云端 API
- **抖音改版会失效**：页面结构变了，抓取逻辑要跟着改
- **转写有错字**：whisper small 对专有名词会听错（Better Sidebar → Battle Sidebar），笔记里会用「注意」标出可疑处
- **官方章节要点不是每条都有**：冷门或刚发布的视频没有，会退到完整流程

## 隐私

- 视频、音频、截图、转写、缓存**全部留在本机** `data/`
- 只有启用云端 API 时，才会把**文字**（转写 + 画面描述）发出去；视频本身不上传
- `data/`、`config.json` 已在 `.gitignore` 里，别把 key 和登录态提交上去

## 许可

MIT
