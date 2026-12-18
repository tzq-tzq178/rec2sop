"""Generate a simulated screen recording with known ground-truth steps.

Scenario: 云笔记 App 新建会议记录并分享 (6 steps).
Each screen is held ~2.5s with a moving cursor + click highlight.
Ground truth is written to examples/ground_truth.json.
"""
import json, subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
W, H, FPS = 1280, 720, 10
FONT = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"
def font(size): return ImageFont.truetype(FONT, size)

BG = (245, 246, 250); BAR = (255, 255, 255); BLUE = (30, 120, 255)
DARK = (30, 30, 40); GRAY = (130, 135, 145); GREEN = (40, 180, 90)

def base(title):
    img = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 72], fill=BAR)
    d.text((36, 20), title, font=font(32), fill=DARK)
    return img, d

def button(d, box, text, fill=BLUE, fg=(255, 255, 255), size=28):
    d.rounded_rectangle(box, radius=14, fill=fill)
    tw = d.textlength(text, font=font(size))
    d.text(((box[0]+box[2]-tw)/2, (box[1]+box[3]-size)/2 - 2), text, font=font(size), fill=fg)
    return ((box[0]+box[2])//2, (box[1]+box[3])//2)

def card(d, box, title, sub=""):
    d.rounded_rectangle(box, radius=16, fill=(255, 255, 255), outline=(225, 228, 235), width=2)
    d.text((box[0]+28, box[1]+22), title, font=font(30), fill=DARK)
    if sub: d.text((box[0]+28, box[1]+66), sub, font=font(24), fill=GRAY)

def cursor(img, x, y, click=False):
    d = ImageDraw.Draw(img)
    if click:
        d.ellipse([x-34, y-34, x+34, y+34], outline=(255, 90, 60), width=5)
    d.polygon([(x, y), (x, y+38), (x+11, y+29), (x+18, y+46), (x+26, y+42),
               (x+19, y+26), (x+32, y+26)], fill=(20, 20, 20), outline=(255, 255, 255))

# --- screens: (draw_fn, cursor_target) ---
def s1():
    img, d = base("云笔记 · 首页")
    card(d, [60, 120, 1220, 250], "产品需求讨论", "昨天 18:20")
    card(d, [60, 280, 1220, 410], "读书笔记：系统之美", "周一 09:12")
    card(d, [60, 440, 1220, 570], "旅行清单", "上周五 21:03")
    t = button(d, [980, 600, 1220, 680], "+ 新建笔记")
    return img, t

def s2():
    img, d = base("选择模板")
    card(d, [60, 120, 600, 320], "空白笔记", "从零开始写")
    card(d, [660, 120, 1220, 320], "会议记录", "议程 / 结论 / 待办")
    card(d, [60, 360, 600, 560], "日报", "今日完成 / 明日计划")
    card(d, [660, 360, 1220, 560], "读书笔记", "摘录 / 感想")
    d.rounded_rectangle([660, 120, 1220, 320], radius=16, outline=BLUE, width=5)
    return img, (940, 220)

def s3():
    img, d = base("会议记录")
    d.rounded_rectangle([60, 120, 1220, 210], radius=12, fill=(255,255,255),
                        outline=BLUE, width=3)
    d.text((90, 145), "项目周会", font=font(36), fill=DARK)
    d.rectangle([90+d.textlength("项目周会", font=font(36))+6, 148,
                 90+d.textlength("项目周会", font=font(36))+10, 190], fill=DARK)
    d.text((90, 260), "在此输入正文…", font=font(28), fill=GRAY)
    button(d, [1050, 16, 1220, 60], "保存", size=24)
    return img, (300, 165)

def s4():
    img, d = base("会议记录")
    d.text((90, 140), "项目周会", font=font(40), fill=DARK)
    body = ["议程：Q1 路线图评审", "结论：先做移动端改版，2 月底上线",
            "待办：小王出排期表，周五前同步"]
    for i, line in enumerate(body):
        d.text((90, 240 + i*64), "· " + line, font=font(30), fill=(60, 60, 70))
    button(d, [1050, 16, 1220, 60], "保存", size=24)
    return img, (400, 370)

def s5():
    img, _ = s4()
    d = ImageDraw.Draw(img)
    t = button(d, [1050, 16, 1220, 60], "保存", fill=GREEN, size=24)
    return img, t

def s6():
    img, d = base("项目周会")
    d.rounded_rectangle([340, 180, 940, 540], radius=20, fill=(255,255,255),
                        outline=(225,228,235), width=2)
    d.text((560, 230), "✓ 保存成功", font=font(40), fill=GREEN)
    d.text((430, 320), "笔记已同步到云端", font=font(28), fill=GRAY)
    t = button(d, [480, 410, 800, 490], "分享给同事")
    return img, t

SCREENS = [s1, s2, s3, s4, s5, s6]
GROUND_TRUTH = [
    "在首页点击右下角「+ 新建笔记」按钮",
    "在模板列表中选择「会议记录」模板",
    "输入笔记标题「项目周会」",
    "输入正文：议程、结论、待办三行内容",
    "点击右上角「保存」按钮",
    "保存成功后点击「分享给同事」",
]

def main():
    frames_dir = ROOT / "examples" / "demo_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    prev_target = (200, 400)
    for fn in SCREENS:
        img, target = fn()
        hold = int(2.2 * FPS)
        move = int(0.8 * FPS)
        for i in range(move):  # cursor glides to target
            f = img.copy()
            x = int(prev_target[0] + (target[0]-prev_target[0]) * (i+1)/move)
            y = int(prev_target[1] + (target[1]-prev_target[1]) * (i+1)/move)
            cursor(f, x, y)
            f.save(frames_dir / f"f{n:04d}.png"); n += 1
        for i in range(hold):
            f = img.copy()
            cursor(f, target[0], target[1], click=(i in (2, 3)))
            f.save(frames_dir / f"f{n:04d}.png"); n += 1
        prev_target = target
    out = ROOT / "examples" / "demo.mp4"
    subprocess.run(["ffmpeg", "-y", "-framerate", str(FPS),
                    "-i", str(frames_dir / "f%04d.png"),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
                   check=True, capture_output=True)
    (ROOT / "examples" / "ground_truth.json").write_text(
        json.dumps({"scenario": "云笔记新建会议记录并分享",
                    "steps": GROUND_TRUTH}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(f"wrote {out} ({n} frames)")

if __name__ == "__main__":
    main()
