# 真实示例：如何上传图片到 Wikimedia Commons

这不是模拟数据。源视频是一段真实的教学录屏，SOP 由 rec2sop 真实生成，未做人工润色（保留原始输出，包括每步的「待确认」标记）。

## 来源与授权

- 源视频：*How to Upload an Image to Wikimedia Commons (A Beginner's Guide 2025)*，作者 Dev Jadiya
- 链接：https://commons.wikimedia.org/wiki/File:How_to_Upload_an_Image_to_Wikimedia_Commons_(A_Beginner%27s_Guide_2025).webm
- 授权：CC0 1.0（公有领域），截图随之可自由使用
- 视频时长 119 秒，1920×1080

## 生成参数

- 模型：qwen3-vl-plus（阿里云百炼，BYOK）
- 耗时：约 35 秒，1 次模型调用
- 关键帧：24 张；生成步骤：14 步
- 命令：`rec2sop tutorial.webm -o sop-out --title "如何上传图片到 Wikimedia Commons"`

## 已知瑕疵（原始输出，未修）

- 前两步（打开浏览器、搜索）可合并，属于废话步骤
- 步骤 5 称密码「留空」，实际为浏览器预填
- 每步挂「待确认」标记，发布前需人工核对

这正是 rec2sop 的定位：AI 起草、人来修，几分钟改完而不是从零写。
