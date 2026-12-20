# rec2sop

**把软件操作录屏，快速整理成可编辑、带截图的标准操作步骤（SOP）。**

录一次操作，rec2sop 抽取关键帧、让视觉模型还原操作流程，生成带编号
步骤、对应截图和时间戳的 Markdown SOP，可直接放进 wiki、Notion 或仓库。
默认中文输出；本地 Web UI 里可改步骤、调整点击标记、脱敏打码，再导出
Markdown / HTML / PDF。截图带编号红圈，标明点哪里。

[English README](README.md) · [功能状态](docs/feature-status.md)

![rec2sop 演示：左边录屏，右边生成 SOP](assets/demo.gif)

**真实示例（非模拟）**：一段 CC0 教学录屏（上传图片到 Wikimedia Commons，119 秒）经 qwen3-vl-plus 约 35 秒生成 14 步中文 SOP，原始输出未润色——[examples/real-wikimedia-upload/](examples/real-wikimedia-upload/)

![真实生成的 SOP 步骤与点击标记](examples/real-wikimedia-upload/screenshots/step-06.jpg)

**v0.8.1 Preview（种子版）**——早期用户版，不是 1.0。零 key demo 与
导出链已在 Windows + Linux 验证；真实模型生成仍为实验性，步骤质量
还没到「不用看就信」的程度——人类盲测里每段录屏约需改 5–6 处。
演示 GIF 与包内 demo 录屏均为模拟素材。种子反馈模板：
`docs/seed-feedback.md`。

## 定位与首发范围（冻结）

只打一个钉子：**一段操作录屏 → 可执行的中文 SOP**（后台配置、软件
操作、排查步骤），不是视频摘要/会议纪要。AI 先出初稿，人在
本地 Web 编辑器几分钟改完，每步可追溯到关键帧与时间戳。核心路径：
CLI 一条命令 + 本地 Web 拖拽编辑 + 导出 MD/HTML/PDF + 点击标记 +
打码 + BYOK 模型。插件/API 服务/桌面壳/浏览器扩展/批量为实验性
路线图，非首发主叙事。生成前会做录制质量预检，并扫描生成文本中
的敏感信息（只报类型与打码样本）。

## 快速开始

需要 Python ≥ 3.10 和 PATH 里的 `ffmpeg`。尚未上 PyPI，源码安装：

```bash
git clone https://github.com/tzq-tzq178/rec2sop rec2sop && cd rec2sop
pip install -e .
```

首次运行不顺？`rec2sop doctor` 离线检查 Python、ffmpeg/ffprobe、
Pillow、provider 配置（只报环境变量名与端点 host，绝不回显 key 值）
和输出目录可写性，每项给一句修法；缺 API key 只是警告不是失败，
因为 `--mock` 不需要 key。

零 key 先试流程（占位步骤，管线全跑）：

```bash
rec2sop demo -o sop-out
# 包内模拟录屏离线演示：占位步骤、管线全跑、零 key、不联网
# 源码目录里等价写法：rec2sop examples/demo.mp4 -o sop.md --mock
```

真实运行（自带 key，任意 OpenAI 兼容视觉端点）：

```bash
export REC2SOP_API_KEY=<你的key>
export REC2SOP_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
export REC2SOP_MODEL=qwen3-vl-plus
rec2sop recording.mp4 -o sop.md
```

长录屏：调大 `--max-frames` 并加 `--chunk-frames`（如
`--max-frames 72 --chunk-frames 12`），关键帧按 1 帧重叠分段、每段一次
模型调用，不再把长流程压薄到 24 帧；步骤自动映射回全局帧号、边界去重、
token 用量汇总，`steps.json` 记录 `model_calls`。默认单次调用。

运行进度打到 stderr（stdout 保持 JSON），`--quiet` 可关；参数写错
（如 `--max-frames 1`、阈值越界、字幕/插件路径不存在）会直接报错退出，
不会白跑抽帧或模型调用。

或用 `--provider` 预设（bailian 已实测；openai/anthropic/gemini/
openrouter/ollama 为实验性，见 docs/feature-status.md）。

Web UI（拖拽上传、编辑、打码、导出）：

```bash
rec2sop serve            # http://127.0.0.1:8765
rec2sop serve --mock     # 零 key 演示
rec2sop export sop-out   # 已有 SOP 离线再导出 HTML（--format pdf/zip/md），不调模型
```

## 实测与边界

- 模拟录屏：18s 演示 6/6 步、32s 高难模拟 10/10 步（精确率 83%）。
- 脚本化真实应用录制（真实桌面应用+鼠标轨迹，非人工录屏）6 段、
  29 个 gold 步骤：召回 100%、精确率 85%、顺序 100%、截图匹配
  93%（27/29 步绑定关键帧在 gold 锚点 ±2s 内；meeting 80%、
  leave 86%，其余 100%；证据帧改绑后，改绑前同一模型输出为
  83% / 24/29），人工核查另发现
  1 处对象误读。详见 `evaluation/README.md`，可用
  `rec2sop eval <gold.json> <steps.json>` 复跑。
- 成本实测（qwen3-vl-plus）：9–22s 录屏约 6–10k tokens、墙钟约 8–16s；
  本地抽帧 6 分钟录屏 3.9s（单次解码，旧路径 8.6s）。
- 其他：旁白字幕融合（.srt/.vtt）、文档模板、批量转 SOP 库、
  0–100 质量自检（`rec2sop check` 离线复评）、点击标记。
- 人类盲测（5 段公开教程剪辑、38 个 gold 步骤）：最新复跑召回
  45%（17/38）、精确率 47%（17/36），每段约需人工改 5–6 处；
  这才是真实使用口径，上面的脚本语料数字只是上限（脚本 guard
  后续复跑为 26/29）。详见 `docs/BENCHMARKS.md`。
- 未验证：真实长录屏、百炼外 provider 实跑。GitHub CI 已随
  首次推送启用（Linux/Windows 测试矩阵 + gitleaks 扫描）。召回 100% 是六段脚本化语料上
  词重叠口径的上限，不是真实用户准确率；截图匹配改绑后 93%
  （改绑前 83%），剩余未命中仍是证据帧偏早。发布前请在 Web UI
  核对步骤，模型可能补出似是而非的步骤。

## 步骤状态与证据帧

每步带四种状态之一：**已验证**（绑定关键帧且步骤实体能在证据帧
OCR/字幕文本中找到）、**待确认**（已绑定但本地无法核实实体，
无 OCR/字幕时多数步骤在此档——绑定不等于验证）、**有冲突**
（实体与证据文本同槽位数值矛盾，如步骤写 3 号、画面文字 2 号）、
**无依据**（未绑定关键帧）。证据不足的步骤只标记不删除：Web UI
有徽标与状态筛选，导出 Markdown/HTML/PDF 标题带 ⚠️ 标记，
`steps.json` 带 `status` 与 `status_reasons`，质量报告带状态
分布。判定是启发式文本匹配，已验证只表示实体出现在证据文本中，
不保证语义正确。

**证据帧二次抽取**为可选（`--refine-evidence`）：在原视频中按
每步证据时间戳 ±2 秒窗口重抽候选帧，取窗口内最大画面变化之后
的一帧作截图，不调模型，发送前打码区域对二次帧同样生效。
默认关闭：人类盲测锚点未改善（3/22 → 2/22），采样关键帧仍是
默认证据。

## 隐私

关键帧只发送到你配置的端点；`--mock`/本地 Ollama 不出本机。固定敏感
区域可用 `--pre-redact x,y,w,h`（可重复，归一化坐标）或
`--pre-redact-top 0.08` 在 OCR/模型调用**前**涂黑，导出继承；Web UI
上传前也有同样的发送前打码（顶栏快捷 + 自定义区域）。Web UI 默认
还有**发送前预览确认**：先展示将发送的关键帧与脱敏后字幕/OCR
文本，打码区域以黑框覆盖显示，可拖框新增、点删、改脱敏文本，
确认后才调用模型，取消则删临时文件、模型零调用。区域需手动
指定，无自动检测，区域外内容仍会发送。生成后在截图上拖框的导出
打码只在导出时生效，**不能**对视觉模型隐藏内容。字幕/OCR 文本默认
在发送前脱敏：密钥、令牌、密码赋值、邮箱、手机号、身份证、URL
凭据、内网 IP 替换为 `[email]` 等占位符，计数进警告/JSON/
`steps.json`，原文不回显；`--no-text-redact` 可关闭。仅正则形状，
画面里可见或形状不同的秘密仍会发送——含敏感信息且
无法涂净的录屏请用本地模型。详见
`docs/data-flow-and-privacy.md` 与 `SECURITY.md`。Web API 的
变更类调用要求自定义请求头 + loopback Origin（CSRF 防护），恶意
网页无法借你的本地服务盗刷模型额度；非 localhost 绑定无 token
直接拒绝启动。Web 任务临时目录（含上传录屏原件）在退出/Ctrl+C/
SIGTERM 时删除；崩溃/SIGKILL/断电遗留的目录在下次启动时按 2 小时
保留期限清理，不误删其他实例的活跃任务。

MIT License。更新记录见 `CHANGELOG.md`，贡献见 `CONTRIBUTING.md`。
