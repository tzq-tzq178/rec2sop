#!/usr/bin/env python3
"""Regenerate README demo assets from the committed example output.

Left: the recording frame for the current step. Right: the SOP being
built step by step (real titles from examples/sop-out/steps.json).
Outputs assets/demo.gif, assets/demo-poster.png, assets/sop-preview.png.
No model call, no network.
"""
import json
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
FONT_B = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
W, H = 1080, 608
BG, PANEL, INK, MUTED, ACCENT, LINE = (
    (17, 24, 39), (255, 255, 255), (17, 24, 39),
    (100, 116, 139), (37, 99, 235), (226, 232, 240),
)


def font(size, bold=False):
    return ImageFont.truetype(FONT_B if bold else FONT, size)


def wrap(draw, text, fnt, width):
    lines, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=fnt) > width and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def frame_image(step_idx, steps, shots):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((28, 18), "rec2sop", font=font(30, True), fill=(255, 255, 255))
    d.text((170, 28), "screen recording  →  SOP with screenshots",
           font=font(19), fill=(148, 163, 184))
    # left: recording
    shot = shots[step_idx].resize((596, 335))
    img.paste(shot, (28, 84))
    d.rounded_rectangle([28, 84, 624, 419], radius=10, outline=(71, 85, 105), width=2)
    d.rounded_rectangle([40, 94, 238, 124], radius=15, fill=(17, 24, 39))
    d.ellipse([52, 101, 68, 117], fill=(239, 68, 68))
    d.text((76, 98), f"REC  step {step_idx + 1}/{len(steps)}",
           font=font(17, True), fill=(255, 255, 255))
    d.text((28, 436), "1. Record the task once", font=font(20, True), fill=(255, 255, 255))
    d.text((28, 468), "ffmpeg hybrid keyframes → vision model → steps",
           font=font(17), fill=(148, 163, 184))
    d.text((28, 540), "$ rec2sop demo.mp4 -o sop.md",
           font=font(19, True), fill=(74, 222, 128))
    # right: SOP panel
    d.rounded_rectangle([652, 84, 1052, 572], radius=12, fill=PANEL)
    d.text((676, 102), "sop.md", font=font(20, True), fill=INK)
    d.text((770, 106), "auto-generated", font=font(15), fill=MUTED)
    d.line([676, 140, 1028, 140], fill=LINE, width=2)
    y = 156
    for i, s in enumerate(steps[: step_idx + 1]):
        active = i == step_idx
        d.ellipse([676, y + 2, 700, y + 26], fill=ACCENT if active else (203, 213, 225))
        d.text((683, y + 4), str(i + 1), font=font(15, True), fill=(255, 255, 255))
        for j, line in enumerate(wrap(d, s["title"], font(18, active), 300)):
            d.text((712, y + j * 24), line, font=font(18, active),
                   fill=INK if active else MUTED)
            y += 24
        y += 14
    if step_idx == len(steps) - 1:
        d.rounded_rectangle([676, 508, 1028, 548], radius=8, fill=(220, 252, 231))
        d.text((692, 518), "✓ 6 steps · screenshots matched",
               font=font(16, True), fill=(22, 101, 52))
    return img


def main():
    steps = json.loads((ROOT / "examples/sop-out/steps.json").read_text())["steps"]
    shots = [Image.open(ROOT / f"examples/sop-out/screenshots/step-{i+1:02d}.jpg")
             for i in range(len(steps))]
    ASSETS.mkdir(exist_ok=True)
    frames = [frame_image(i, steps, shots) for i in range(len(steps))]
    durations = [900] * (len(frames) - 1) + [2200]
    frames[0].save(ASSETS / "demo.gif", save_all=True, append_images=frames[1:],
                   duration=durations, loop=0, optimize=True)
    frames[-1].save(ASSETS / "demo-poster.png", optimize=True)
    # SOP document preview: final step detail + screenshot, doc-style
    img = Image.new("RGB", (900, 640), PANEL)
    d = ImageDraw.Draw(img)
    d.text((48, 36), "操作 SOP（由录屏自动生成）", font=font(30, True), fill=INK)
    d.text((48, 84), "来源视频 demo.mp4 · 关键帧 6 张 · 步骤 6 步",
           font=font(17), fill=MUTED)
    y = 128
    for i, s in enumerate(steps[:3]):
        d.text((48, y), f"步骤 {i+1}：{s['title']}", font=font(21, True), fill=INK)
        y += 32
        for line in wrap(d, s["detail"], font(17), 800)[:2]:
            d.text((48, y), line, font=font(17), fill=(51, 65, 85))
            y += 26
        y += 12
    img.paste(shots[2].resize((480, 270)), (48, y + 4))
    d.text((552, y + 4), "…", font=font(28), fill=MUTED)
    d.text((552, y + 48), "每步配对应截图\nMarkdown / HTML / PDF 导出\nWeb UI 可编辑、打码",
           font=font(18), fill=(51, 65, 85), spacing=10)
    img.save(ASSETS / "sop-preview.png", optimize=True)
    for p in sorted(ASSETS.iterdir()):
        print(p.name, p.stat().st_size)


if __name__ == "__main__":
    main()
