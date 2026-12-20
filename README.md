# rec2sop

**把软件操作录屏，整理成可执行的中文 SOP——不是视频摘要。**

只打一个钉子：*一段你做事的录屏 → 一份带编号、带截图、同事不用看
视频就能照做的步骤文档（Markdown/HTML）。* 适用于后台配置、软件
操作、排查流程。AI 先出初稿，你在本地 Web 编辑器里改完——每一步
都能追溯到它的关键帧和时间戳。

录一次操作，rec2sop 抽取关键帧、让视觉模型还原操作流程，生成带编号
步骤、对应截图和时间戳的 Markdown SOP，可直接放进 wiki、Notion 或
仓库。默认中文输出；`--lang` 还支持 en/ja/ko/es。生成后在本地 Web
UI 里改步骤、调整点击标记、脱敏打码，再导出 Markdown / HTML / PDF。
截图带编号红圈，标明点哪里。

[English README](README.en.md) · [功能状态](docs/feature-status.md)

![rec2sop 演示：左边录屏，右边生成 SOP](assets/demo.gif)

**真实示例（非模拟）**：一段 CC0 教学录屏（上传图片到 Wikimedia Commons，119 秒）经 qwen3-vl-plus 约 35 秒生成 14 步中文 SOP，原始输出未润色——[examples/real-wikimedia-upload/](examples/real-wikimedia-upload/)

![真实生成的 SOP 步骤与点击标记](examples/real-wikimedia-upload/screenshots/step-06.jpg)

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-%3E%3D3.10-blue.svg)

**v0.8.1 Preview（种子版）**——早期用户版，不是 1.0。零 key demo 与
导出链已在 Windows + Linux 验证；真实模型生成仍为实验性，步骤质量
还没到「不用看就信」的程度——人类盲测里每段录屏约需改 5–6 处。
演示 GIF 与包内 demo 录屏均为模拟素材。种子反馈模板：
`docs/seed-feedback.md`。

## 定位与首发范围（冻结）

只打一个钉子：**一段操作录屏 → 可执行的中文 SOP**（后台配置、软件
操作、排查步骤），不是视频摘要/会议纪要。AI 先出初稿，人在本地
Web 编辑器几分钟改完，每步可追溯到关键帧与时间戳。核心路径：
CLI 一条命令 + 本地 Web 拖拽编辑 + 导出 MD/HTML/PDF + 点击标记 +
打码 + BYOK 模型。插件/API 服务/桌面壳/浏览器扩展/批量为实验性
路线图，非首发主叙事，见 `docs/feature-status.md`。不做：讲座/
演讲、会议纪要、以及「全自动完美 SOP」的承诺（视觉模型会犯错，
所以编辑是一等公民）。生成前会做录制质量预检，并扫描生成文本中
的敏感信息（只报类型与打码样本）。

## 为什么

手写教程意味着：做一遍、每步截图、裁剪、编号、描述，界面一变
再来一遍。而录屏里这些都有了。rec2sop 把你本来要发给同事的
录屏（「你看这个视频吧」）变成他们真正想要的文档——可搜索、
可速览、流程变了能改。

## 快速开始

需要 Python ≥ 3.10 和 PATH 里的 `ffmpeg`。尚未上 PyPI，源码安装：

```bash
git clone https://github.com/tzq-tzq178/rec2sop rec2sop && cd rec2sop
pip install -e .
```

> Windows 提示：装完若提示 `rec2sop: command not found` /
> 「不是内部或外部命令」，是 Python 的 `Scripts` 目录不在 PATH 里。
> 直接用 `python -m rec2sop ...` 代替 `rec2sop ...`（效果相同），
> 或把 `Scripts` 目录加入 PATH 后重开终端。

### 10 秒先试（不用 API key）

```bash
rec2sop demo -o sop-out
# 包内模拟录屏离线演示：占位步骤、管线全跑、零 key、不联网
# 源码目录里等价写法：
rec2sop examples/demo.mp4 -o sop.md --mock
```

首次运行不顺？`rec2sop doctor` 离线检查 Python、ffmpeg/ffprobe、
Pillow、provider 配置（只报环境变量名与端点 host，绝不回显 key 值）
和输出目录可写性，每项给一句修法；缺 API key 只是警告不是失败，
因为 `--mock` 不需要 key。

### 真实运行（自带 key）

任意 OpenAI 兼容视觉端点都行：

```bash
export REC2SOP_API_KEY=<你的key>
export REC2SOP_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
export REC2SOP_MODEL=qwen3-vl-plus     # 任意视觉模型
rec2sop recording.mp4 -o sop.md
```

或用 `--provider` 预设（端点 + 默认模型 + provider 专属 key 环境
变量都替你接好；显式选了 provider 时，`REC2SOP_*` 环境变量不会
覆盖它——照上面的顺序 export 后再加 `--provider ollama`，
帧只会去本地，不会偷偷发到百炼）：

```bash
rec2sop recording.mp4 -o sop.md --provider anthropic   # ANTHROPIC_API_KEY
rec2sop recording.mp4 -o sop.md --provider ollama      # 离线，不用 key
```

| `--provider` | 端点 | 默认模型 | Key 环境变量 | 状态 |
|---|---|---|---|---|
| `bailian`（默认） | DashScope compatible-mode | `qwen3-vl-plus` | `DASHSCOPE_API_KEY` | **已实测** |
| `openai` | api.openai.com | `gpt-4o` | `OPENAI_API_KEY` | 实验性 |
| `anthropic` | api.anthropic.com（原生 Messages API） | `claude-sonnet-4-5` | `ANTHROPIC_API_KEY` | 实验性 |
| `gemini` | Google AI OpenAI 兼容端点 | `gemini-2.5-flash` | `GEMINI_API_KEY` | 实验性 |
| `openrouter` | openrouter.ai | `openai/gpt-4o-mini` | `OPENROUTER_API_KEY` | 实验性 |
| `ollama` | localhost:11434 | `qwen2.5-vl` | —（离线） | 实验性 |
| `custom` | 你的 `REC2SOP_BASE_URL` | 你的 `REC2SOP_MODEL` | `REC2SOP_API_KEY` | 任意 OpenAI 兼容端点；未配置时明确报错，绝不静默回落到百炼 |

目前只有 `bailian` 端到端实测过；其他预设只做了线格式测试（见
`docs/feature-status.md` 与逐能力的 `docs/provider-capabilities.md`
——同一接口，能力不等）。用本地 Ollama 模型则全程离线。

没有静态 key（企业 SSO、签名请求、凭据代理）？把
`REC2SOP_AUTH_HOOK=module:function` 指向你自己的本地可调用对象：
它收到发出的请求，可以注入凭据（也可以返回自己的响应读取器）。
那是你自己的代码，只在设置了该环境变量时加载。

成本实测（qwen3-vl-plus，2026-12-18，脚本化真实应用语料，
每段录屏一次模型调用；人民币花费取决于你的 provider 定价）：

| 录屏 | 关键帧 | Tokens | 墙钟 |
|---|---|---|---|
| 9s 设置流程 | 6 | ~6.1k | ~9s |
| 14s 会议预订 | 6 | ~6.2k | ~12s |
| 15s 报销表单 | 8 | ~7.9k | ~10s |
| 22s 请假向导 | 10 | ~10.0k | ~16s |
| 32s 高难模拟 | 12 | ~11.8k | — |

## Web UI（拖拽、编辑、标注、打码、导出）

```bash
rec2sop serve            # http://127.0.0.1:8765
rec2sop serve --mock     # 零 key 演示模式
```

把录屏拖进浏览器（有上传进度），生成后先改再分享：改标题/详情、
排序、删除、复制、新增步骤、逐步换截图、在标注模式点截图移动该步
的点击标记、画打码框盖住人脸/账号名/令牌（导出时像素化，原图
不动）。上传前还能设发送前打码区域（顶栏 / 自定义 `x,y,w,h`），
每张关键帧在 OCR 和模型调用前就被涂黑。默认还会先出**发送前
预览**：将要发送的关键帧和脱敏后的字幕/OCR 文本原样展示，打码
区域以黑框覆盖——拖框新增、点删、改脱敏文本，确认后才发生第一
次模型调用，取消则删临时文件、模型零调用。编辑自动存在浏览器里，
服务还开着时刷新页面能恢复上次的 SOP。导出 Markdown（带截图的
zip）、独立 HTML 或 PDF。全程本地运行；API key 只在服务端环境
变量里，永不进浏览器。没 key 时 UI 默认 mock 模式。

![生成的 SOP 预览](assets/sop-preview.png)

## 选项

```
rec2sop <video> [-o sop.md | out-dir] [--mock] [--lang zh|en|ja|ko|es]
                [--provider NAME] [--model ID] [--base-url URL]
                [--template sop|tutorial|checklist|minimal|file]
                [--title TITLE] [--subtitles file.srt] [--no-subtitles]
                [--scene-threshold 0.1] [--max-frames 24]
                [--chunk-frames 0]
                [--min-interval 0.8] [--ocr] [--no-annotate]
                [--pre-redact X,Y,W,H] [--pre-redact-top 0.08]
                [--no-text-redact]
                [--plugin-dir DIR] [--min-quality 70] [--quiet]
rec2sop demo [-o sop-out] [--lang zh] [--quiet]  # 包内离线演示
rec2sop <dir-or-videos...> -o library/ [--jobs 2] [--recursive]  # 批量
rec2sop serve [--host 127.0.0.1] [--port 8765] [--mock]
              [--api-token T] [--cors-origin O]
rec2sop desktop [--port 8765] [--mock] [--no-browser]  # serve + 打开浏览器
rec2sop doctor [--provider NAME] [-o out-dir] [--json]  # 离线环境检查
rec2sop check <sop-dir|steps.json> [--min-quality 70]
rec2sop eval <gold.json> <steps.json|sop-dir> [--markdown]
               [--threshold 0.35] [--min-recall 0.9] [--screenshot-tolerance 2.0]
               # 对 gold 算召回/精确率/顺序/证据/截图匹配
rec2sop export <sop-dir|steps.json|sop.md> [--format md|zip|html|pdf]
               [-o out] [--template T] [--title T] [--lang L]
               # 已有 SOP 离线再导出，不调模型
```

- **不重新生成、只再导出**：`rec2sop export sop-out` 从已有的
  `steps.json` + `frames/` 渲染 HTML（默认）、PDF、zip 或
  Markdown——不调模型、不用 Web UI。先改 `steps.json` 的措辞，
  导出会照单全收（改渲染出的 `.md` 不会被读回）；
  `--template`/`--title`/`--lang` 覆盖已存的值。`frames/` 被删
  则干净地 exit 2。PDF 导出是整页图片（渲染页，文字不可选），
  这样零额外依赖也能保证中文排版正确。
- `-o sop.md` 写该文件加旁边的 `sop_screenshots/`；`-o out-dir`
  写 `out-dir/sop.md` + `out-dir/screenshots/`。
- `--mock` 用占位步骤跑完整管线，零 key。mock 产物明确标注
  占位稿、不评分（不会给空壳打高分）。
- 运行进度（`extracting keyframes` → `calling vision model` →
  `rendering SOP`）打到 stderr，stdout 保持机器可读的 JSON；
  `--quiet` 关掉全部 stderr（警告、`model_calls`、
  `pre_redaction` 都在 stdout JSON 里）。参数写错（帧数上限、
  阈值、端口、字幕/插件路径不存在）会在抽帧或模型调用前直接
  exit 2，不会白跑。
- **长录屏**：调大 `--max-frames` 并加 `--chunk-frames`（如
  `--max-frames 72 --chunk-frames 12`），关键帧按 1 帧重叠分段、
  每段一次模型调用，不再把长流程压薄到 24 帧；步骤自动映射回
  全局帧号、边界去重、token 用量汇总，`steps.json` 记录
  `model_calls`。默认单次调用。
- **敏感区域**：固定敏感区域可用 `--pre-redact x,y,w,h`（可重复，
  归一化坐标）或 `--pre-redact-top 0.08`（浏览器顶栏、账号角落）
  在 OCR/模型调用**前**涂黑，导出继承；Web UI 上传前也有同样的
  发送前打码（顶栏快捷 + 自定义区域）。区域需手动指定，无自动
  检测。生成后在截图上拖框的导出打码只在导出时生效，**不能**
  对视觉模型隐藏内容。
- **敏感文本**：字幕/OCR 文本默认在发送前脱敏——密钥、令牌、
  密码赋值、邮箱、手机号、身份证、URL 凭据、内网 IP 替换为
  `[email]`、`[mobile]` 等保留步骤语义的占位符；计数进警告、
  stdout JSON 和 `steps.json`（`text_redaction`），原文不回显；
  `--no-text-redact` 可关闭。仅正则形状：画面里可见或形状不同的
  秘密仍会发送。
- `--ocr` 在装了 tesseract 时把本地 OCR 文本加入提示（小字的
  可选兜底；没装则跳过）。语言包会探测并优雅回落；重复的 UI
  文本跨帧去重。
- `--no-annotate` 关闭截图上的编号点击标记（默认开启，前提是
  模型定位到了点击目标）。
- **旁白字幕融合**：旁挂的 `recording.srt`/`.vtt`（或
  `recording.zh.srt`）、内嵌字幕流（mkv/mp4）或
  `--subtitles file.srt` 会对齐到关键帧时间线交给模型——旁白
  带着像素里没有的意图。冲突时以画面为准。`--no-subtitles`
  关闭自动检测。只有音频没字幕？先用任意 Whisper 工具转出
  `.srt` 再传进来。
- **模板**：`--template tutorial|checklist|minimal` 或你自己的
  文件（占位符 `$title $source $steps $checklist $transcript
  $date`）；`--title` 设文档标题。
- **批量**：传一个目录或多个视频；每个有自己的子目录，外加
  `index.md` 和 `batch-summary.json`。一段坏录屏不会拖垮其余的。
  `--jobs` 限制并行度。
- **质量自检**：每次运行给结果打 0–100 分（帧覆盖、重复、顺序、
  过薄/含糊文本、点击标记、证据绑定、时间间隔），写进
  `steps.json`、CLI 输出和 Web UI。每步带 `evidence` 块
  （关键帧序号/id、时间戳、场景/采样来源），绑定到它来源的
  那一帧。`--min-quality 70` 让低于门槛的生成 exit 3（产物
  照写）——适合 CI。`rec2sop check` 离线复评已有 SOP。只是
  结构检查，无法验证步骤与录屏是否相符；mock 占位稿不评分，
  `--min-quality` 对 mock 直接不通过。
- **步骤验证状态**：每步带四种状态之一：**已验证**（绑定关键帧
  且步骤实体能在证据帧 OCR/字幕文本中找到）、**待确认**（已
  绑定但本地无法核实实体，无 OCR/字幕时多数步骤在此档——绑定
  不等于验证）、**有冲突**（实体与证据文本同槽位数值矛盾，如
  步骤写 3 号、画面文字 2 号）、**无依据**（未绑定关键帧）。
  证据不足的步骤只标记不删除：Web UI 有徽标与状态筛选，导出
  Markdown/HTML/PDF 标题带 ⚠️ 标记，`steps.json` 带 `status`
  与 `status_reasons`，质量报告带状态分布。判定是启发式文本
  匹配，已验证只表示实体出现在证据文本中，不保证语义正确。
- **证据帧二次抽取**为可选（`--refine-evidence`）：在原视频中
  按每步证据时间戳 ±2 秒窗口重抽候选帧，取窗口内最大画面变化
  之后的一帧作截图，不调模型，发送前打码区域对二次帧同样
  生效。默认关闭：人类盲测锚点未改善（3/22 → 2/22），采样
  关键帧仍是默认证据。

### 实验性（已实现，未真实验证）

- **插件**：`--plugin-dir ./my-plugins` 加载你自己的本地 `.py`
  钩子（`transform_steps`、`on_quality`）。仅主动开启，永不
  下载；插件崩溃只是警告，不会让运行失败。
- **API 服务模式**：`serve` 同时是本地 API（`/api/health`、
  `/api/openapi.json`、上传/导出/质量），可选 bearer token
  鉴权与 CORS——见 [docs/API.md](docs/API.md)。浏览器扩展
  （`extension/`，加载未打包）和 PyInstaller 桌面打包
  （`packaging/`、`rec2sop desktop`）都骑在它上面。
- 更多 provider 与 ja/ko/es 输出：见 `docs/feature-status.md`。

## 工作原理

1. **混合抽帧**——ffmpeg 场景变化检测*加*周期采样（并发跑），
   合并。只靠场景检测会漏真实 UI 跳转（侧栏/顶栏不变，场景分
   很低）；只靠采样会漏短命弹窗。两者并集都覆盖，且长录屏
   必须砍帧时优先保留检测到的场景变化，弹窗帧永远不是被丢的
   那个。
2. **顺序去重**——感知哈希（dHash）；一帧只在与上一保留帧相同
   时才丢，所以回到之前的界面仍算新步骤。最小间隔驯服滚动。
3. **步骤还原**——全部关键帧（带真实时间戳）一次调用交给视觉
   模型；提示词处理滚动、弹窗、下拉、toast、渐进输入和窗口
   切换，并要求给出每步的点击位置。端点瞬时故障（429/5xx、
   连接重置）退避重试。
4. **合并 + 渲染**——重复步骤合并、按时间排序，写出 Markdown，
   每步一张截图，点击标记画在截图上。

## 实测

- `examples/demo.mp4`——模拟 18s 录屏（建会议纪要、分享）：
  **6/6 步**还原，输入文本逐字准确。
- `examples/hard.mp4`——高难模拟 32s 录屏（报销单：滚动、
  下拉、两个相似弹窗、文件选择窗口、15px 小字、crf-34 压缩
  +模糊）：**10/10 步**还原，金额/日期/单号准确；多出 2 步
  「确认」（精确率 10/12）。产物：`examples/hard-out/sop.md`。

本地管线在 mock 模式下每段约 1–2s（`docs/BENCHMARKS.md`）；
6 分钟录屏抽帧 3.9s（单次解码分流图，旧路径 8.6s）；模型调用
占大头。更多配方（旁白、模板、批量、插件）：
`examples/README.md`。

- `evaluation/corpus/`——六段**脚本化真实应用录制**（真实 Tk
  桌面应用在 Xvfb 下被驱动、x11grab 录制；非人工录屏；表单、
  向导、搜索列表、删除对话框流程）：29 个 gold 步骤，召回
  100%、精确率 85%、顺序 100%、截图匹配 93%（27/29 步绑定
  关键帧在 gold 锚点 ±2s 内；meeting 80%、leave 86%，其余
  100%——证据帧改绑之后，把共用同一早期帧的步骤摊到后面的
  结果帧上；同一模型输出改绑前为 83% / 24/29，未命中是步骤
  文字正确但动作还在进行中），可用 `rec2sop eval` 复跑；人工
  核查另发现 1 处对象误读，token 匹配看不见。细节与发现的
  失败模式：`evaluation/README.md`。

## 已验证范围 / 已知边界

已验证：短而聚焦的录屏（9–32s、一个任务）、表单式桌面/Web UI、
中文 SOP 输出、qwen3-vl-plus。上面的召回 100% 是六段脚本化
录制上词重叠口径的上限——不是真实用户准确率——另有 1 处已披露
的对象误读，截图匹配改绑后 93%（改绑前 83%；剩余未命中仍是
证据帧偏早）。未验证：我们自己带鼠标轨迹/动画/通知的人工录屏
（下面的公开教程盲测是最接近的代理）、长（>3min）或多窗口
流程、百炼外 provider 实跑、OCR 路径。（demo/导出链已在
Windows + Linux 验证；Windows 上人工录屏的真实模型生成尚未
验证。）人类盲测（5 段公开教程剪辑、38 个 gold 步骤）：最新
复跑召回 45%（17/38）、精确率 47%（17/36），每段约需人工改
5–6 处——这才是真实使用口径，上面的脚本语料数字只是上限
（脚本 guard 后续复跑为 26/29）。详见 `docs/BENCHMARKS.md`。
发布前请在 Web UI 核对步骤，模型可能补出似是而非的步骤或读错
标签——这正是编辑功能存在的原因。

## 隐私

- 关键帧只发送到你配置的端点（`REC2SOP_BASE_URL`）；用 Ollama
  可全程本地。CLI 在模型调用前打印发送前通知（帧数、
  provider/模型/host），Web UI 在上传前明示。
- Web UI 默认绑定 `127.0.0.1`，key 永不暴露给浏览器。变更类
  API 调用要求自定义请求头 + loopback Origin（CSRF 防护），
  恶意网页无法借你的本地服务盗刷模型额度；非 localhost 绑定
  无 `--api-token` 直接拒绝启动，非回环绑定还会打印明文 HTTP
  警告且 token 至少 16 字符。
- Web 任务临时目录（含上传录屏原件）在退出/Ctrl+C/SIGTERM 时
  删除；崩溃/SIGKILL/断电遗留的目录在下次启动时清理——属主
  心跳超过 2 小时且属主进程已消失的才删，运行中实例的活跃任务
  心跳常新、永不被扫（活 pid 宽限上限 24 小时）。属主标记
  原子写入；损坏或缺失的标记不视为过期——目录自首次发现起
  保留 24 小时（可靠记录，不被重启重置）后才回收。保留期用
  墙钟时间：时钟前跳可能提前结束、后跳可能延长——已接受的
  残余风险。
- 分享前打码：在人脸、账号名、令牌上画框；框在导出时生效、
  原图不动，且**不能**对视觉模型隐藏内容（生成发生在编辑
  之前）。要对模型本身隐藏固定区域，生成前设发送前打码
  （CLI `--pre-redact` / Web 发送前控制）；字幕/OCR 文本默认
  发送前脱敏（`--no-text-redact` 可关）。画面完全不能出本机
  的录屏请用本地模型。
- 完整数据流：`docs/data-flow-and-privacy.md`。威胁模型与审计
  记录：`SECURITY.md`。

## FAQ

**需要 API key 吗？** 真实步骤还原需要——任意 OpenAI 兼容视觉
模型（BYOK）。`--mock` 用占位步骤跑完整管线，可以先评估流程。

**支持什么视频格式？** ffmpeg 能读的都行（mp4/mov/webm/mkv…）。
短而聚焦的录屏（30s–3min、一个任务）效果最好。竖屏手机录屏
会等比缩放到双轴 1280px 以内。

**输出什么语言？** 默认中文；`--lang` 支持 zh/en/ja/ko/es
（提示词、标题、mock 步骤和导出都本地化）。录屏界面语言不必
与 SOP 语言一致。

**为什么不直接发视频？** 视频不可搜索、不能速览、过期了也没人
知道。SOP 可以 diff、可以改、流程变了能再导出。

## 路线图

- [x] 核心 CLI：混合抽帧、步骤合并、mock 模式、zh/en/ja/ko/es
- [x] 多 provider BYOK（百炼/OpenAI/Anthropic/Gemini/OpenRouter/Ollama）
- [x] 旁白字幕融合（旁挂 / 内嵌 / 显式 .srt/.vtt）
- [x] 批量模式（目录 -> SOP 库 + 索引）、文档模板
- [x] 可编辑 Web UI，导出前改步骤（Markdown/HTML/PDF）
- [x] 打码（分享前在人脸 / 账号区域画框）
- [ ] 真实录屏加固（鼠标轨迹、动画、通知）
- [x] 截图点击标记（模型定位，Web UI 可编辑）
- [x] 质量自检 + `--min-quality` CI 门槛、插件钩子
- [x] `doctor` 离线诊断、离线 `export` 再导出、发送前区域/文本
  脱敏、`--chunk-frames` 长录屏
- [x] API 服务模式（token 鉴权/CORS/OpenAPI）、浏览器扩展、
  桌面打包、安全审计（`SECURITY.md`）
- [ ] PyPI 发布

## 贡献

欢迎 Issue 和 PR——见 `CONTRIBUTING.md`。设计决策记录在
`DECISIONS.md`；提管线改动前请先读它。

MIT License。更新记录见 `CHANGELOG.md`。
