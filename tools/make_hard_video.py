"""Generate a HARD simulated screen recording with known ground truth.

Scenario: 报销系统提交差旅报销 (10 steps). Deliberately includes the
failure modes a clean demo avoids:
  - dense small text (15-18px sidebar / table / footer)
  - a scrolling transition (intermediate frames, not a cut)
  - dropdown menu, two similar modal popups (dedup trap)
  - incremental typing on one screen
  - a file-picker window overlapping the app (multi-window)
  - return to a previous screen, success page with a document number
  - heavy H.264 compression + slight blur (crf 34, gblur)

Ground truth: examples/hard_ground_truth.json
"""
import json
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
W, H, FPS = 1280, 720, 10
SANS = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
SANS_B = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"


def font(size, bold=False):
    return ImageFont.truetype(SANS_B if bold else SANS, size)


BG = (240, 242, 246); BAR = (255, 255, 255); BLUE = (24, 102, 235)
DARK = (28, 30, 38); GRAY = (120, 126, 138); GREEN = (32, 165, 84)
LINE = (222, 226, 233); SIDE = (32, 38, 52)

SIDEBAR = ["工作台", "我的报销", "差旅申请", "发票夹", "审批中心",
           "预算查询", "通讯录", "设置"]


def base(title, active="我的报销"):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 200, H], fill=SIDE)
    d.text((24, 22), "云报销", font=font(24, True), fill=(255, 255, 255))
    d.text((24, 56), "Finance Cloud v3.2.1", font=font(13), fill=(150, 158, 175))
    for i, item in enumerate(SIDEBAR):
        y = 110 + i * 46
        if item == active:
            d.rounded_rectangle([12, y - 6, 188, y + 32], radius=8, fill=BLUE)
        d.text((28, y), item, font=font(17), fill=(235, 238, 245))
    d.rectangle([200, 0, W, 64], fill=BAR)
    d.text((232, 18), title, font=font(24, True), fill=DARK)
    d.text((1010, 22), "张小明 · 财务部", font=font(16), fill=GRAY)
    d.text((232, H - 30), "© 2026 云报销 · 客服热线 400-800-1234 · 隐私政策 · 服务条款",
           font=font(13), fill=(165, 170, 180))
    return img, d


def button(d, box, text, fill=BLUE, fg=(255, 255, 255), size=20):
    d.rounded_rectangle(box, radius=8, fill=fill)
    tw = d.textlength(text, font=font(size))
    d.text(((box[0] + box[2] - tw) / 2, (box[1] + box[3] - size) / 2 - 2),
           text, font=font(size), fill=fg)
    return ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)


def field(d, box, label, value="", placeholder="", size=18):
    d.text((box[0], box[1] - 30), label, font=font(16), fill=GRAY)
    d.rounded_rectangle(box, radius=8, fill=(255, 255, 255), outline=LINE, width=2)
    if value:
        d.text((box[0] + 14, box[1] + (box[3] - box[1] - size) / 2 - 2),
               value, font=font(size), fill=DARK)
    elif placeholder:
        d.text((box[0] + 14, box[1] + (box[3] - box[1] - size) / 2 - 2),
               placeholder, font=font(size), fill=(175, 180, 190))


def cursor(img, x, y, click=False):
    d = ImageDraw.Draw(img)
    if click:
        d.ellipse([x - 30, y - 30, x + 30, y + 30], outline=(255, 90, 60), width=5)
    d.polygon([(x, y), (x, y + 34), (x + 10, y + 26), (x + 16, y + 42),
               (x + 24, y + 38), (x + 17, y + 24), (x + 29, y + 24)],
              fill=(15, 15, 15), outline=(255, 255, 255))


def table(d, x, y, rows, col_w=(300, 220, 220, 220)):
    headers = ["单号", "事由", "金额", "状态"]
    d.rectangle([x, y, x + sum(col_w), y + 40], fill=(246, 248, 251))
    cx = x
    for h, w in zip(headers, col_w):
        d.text((cx + 16, y + 9), h, font=font(16, True), fill=GRAY)
        cx += w
    for r, row in enumerate(rows):
        ry = y + 40 + r * 44
        d.line([x, ry + 44, x + sum(col_w), ry + 44], fill=LINE)
        cx = x
        for cell, w in zip(row, col_w):
            d.text((cx + 16, ry + 11), cell, font=font(16), fill=DARK)
            cx += w


# --- screens: (image, cursor_target) ---
def s1_home():
    img, d = base("我的报销")
    t = button(d, [1020, 84, 1240, 132], "+ 新建报销单")
    table(d, 232, 170, [
        ["BX-20261210-0031", "北京出差住宿", "¥ 1,280.00", "已打款"],
        ["BX-20261208-0027", "客户宴请", "¥ 860.00", "审批中"],
        ["BX-20261205-0019", "办公用品采购", "¥ 342.50", "已打款"],
        ["BX-20261128-0012", "深圳展会交通", "¥ 2,145.00", "已驳回"],
        ["BX-20261120-0008", "培训课程费", "¥ 3,600.00", "已打款"],
    ])
    d.text((232, 440), "共 5 条记录 · 每页 20 条 · 第 1/1 页", font=font(14), fill=GRAY)
    return img, t


def s2_dropdown():
    img, d = base("新建报销单")
    field(d, [280, 150, 760, 202], "报销类型", "请选择报销类型")
    d.rounded_rectangle([280, 206, 760, 206 + 4 * 48], radius=8,
                        fill=(255, 255, 255), outline=LINE, width=2)
    for i, opt in enumerate(["日常费用报销", "差旅报销", "招待费报销", "采购报销"]):
        y = 206 + i * 48
        if opt == "差旅报销":
            d.rectangle([284, y + 2, 756, y + 46], fill=(232, 240, 255))
        d.text((300, y + 12), opt, font=font(18), fill=DARK)
    field(d, [280, 470, 760, 522], "出差事由", placeholder="请输入出差事由")
    return img, (400, 206 + 48 + 24)


def s3_form(typed="上海客户拜访"):
    img, d = base("新建报销单")
    field(d, [280, 150, 760, 202], "报销类型", "差旅报销")
    field(d, [280, 260, 760, 312], "出差事由", typed)
    field(d, [280, 370, 520, 422], "出发日期", "2026-12-20")
    field(d, [560, 370, 760, 422], "返回日期", "2026-12-22")
    d.text((280, 470), "提示：差旅报销需上传交通与住宿发票，单张金额超过 500 元需附行程单。",
           font=font(15), fill=(200, 130, 40))
    d.text((280, 540), "费用明细（向下滚动添加）", font=font(18, True), fill=DARK)
    return img, (520, 286)


def s4_scrolled(rows=()):
    img, d = base("新建报销单")
    d.text((280, 96), "费用明细", font=font(20, True), fill=DARK)
    t = button(d, [1020, 84, 1240, 132], "+ 添加明细")
    if rows:
        table(d, 280, 170, rows, col_w=(340, 260, 200, 160))
    else:
        d.rounded_rectangle([280, 170, 1240, 330], radius=10,
                            fill=(255, 255, 255), outline=LINE, width=2)
        d.text((640, 235), "暂无明细，点击右上角添加", font=font(18), fill=GRAY)
    total = sum(float(r[2].replace("¥", "").replace(",", "")) for r in rows)
    d.text((280, 560), f"合计：¥ {total:,.2f}", font=font(22, True), fill=DARK)
    button(d, [1020, 600, 1240, 652], "提交审批",
           fill=BLUE if rows else (190, 196, 208))
    return img, t


def s5_modal(category, amount):
    img, _ = s4_scrolled(rows=[])
    overlay = Image.new("RGBA", (W, H), (20, 24, 36, 140))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([390, 150, 890, 570], radius=16, fill=(255, 255, 255))
    d.text((430, 182), "添加费用明细", font=font(24, True), fill=DARK)
    field(d, [430, 260, 850, 312], "费用类别", category)
    field(d, [430, 370, 850, 422], "金额（元）", amount)
    d.text((430, 440), "金额需与发票一致，保留两位小数", font=font(14), fill=GRAY)
    button(d, [560, 486, 690, 536], "取消", fill=(238, 240, 244), fg=DARK)
    t = button(d, [710, 486, 850, 536], "确定")
    return img, t


def s7_filepicker():
    img, _ = s4_scrolled(rows=[["交通费", "高铁二等座", "¥ 486.50", "已添加"],
                               ["住宿费", "酒店 2 晚", "¥ 620.00", "已添加"]])
    overlay = Image.new("RGBA", (W, H), (20, 24, 36, 110))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([300, 110, 1020, 610], radius=12, fill=(250, 250, 252),
                        outline=(180, 186, 198), width=2)
    d.rectangle([300, 110, 1020, 162], fill=(236, 238, 242))
    d.text((330, 124), "选择附件文件", font=font(19, True), fill=DARK)
    d.text((930, 124), "✕", font=font(19), fill=GRAY)
    d.text((330, 180), "此电脑 > 文档 > 发票", font=font(15), fill=GRAY)
    files = [("invoice-486.pdf", "86 KB", "2026-12-17 21:04"),
             ("hotel-bill.pdf", "112 KB", "2026-12-17 21:05"),
             ("行程单.png", "340 KB", "2026-12-16 18:22"),
             ("会议纪要.docx", "48 KB", "2026-12-15 09:31")]
    for i, (name, size, mtime) in enumerate(files):
        y = 230 + i * 52
        if i == 0:
            d.rectangle([316, y - 6, 1004, y + 40], fill=(214, 230, 255))
        d.text((340, y), name, font=font(17), fill=DARK)
        d.text((700, y), size, font=font(15), fill=GRAY)
        d.text((800, y), mtime, font=font(15), fill=GRAY)
    t = button(d, [820, 540, 980, 590], "打开")
    return img, t


def s8_back():
    img, _ = s4_scrolled(rows=[["交通费", "高铁二等座", "¥ 486.50", "已添加"],
                               ["住宿费", "酒店 2 晚", "¥ 620.00", "已添加"]])
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([880, 84, 1240, 140], radius=10, fill=(232, 248, 238),
                        outline=GREEN, width=2)
    d.text((904, 100), "✓ 附件 invoice-486.pdf 已上传", font=font(16), fill=GREEN)
    d.text((280, 500), "附件：invoice-486.pdf（86 KB）", font=font(16), fill=GRAY)
    return img, (1130, 626)


def s9_confirm():
    img, _ = s8_back()
    overlay = Image.new("RGBA", (W, H), (20, 24, 36, 140))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([420, 220, 860, 500], radius=16, fill=(255, 255, 255))
    d.text((560, 258), "确认提交？", font=font(26, True), fill=DARK)
    d.text((470, 322), "合计 ¥ 1,106.50，提交后将进入审批流程，",
           font=font(17), fill=GRAY)
    d.text((470, 352), "审批期间不可修改。", font=font(17), fill=GRAY)
    button(d, [500, 420, 630, 470], "再想想", fill=(238, 240, 244), fg=DARK)
    t = button(d, [650, 420, 800, 470], "确认提交")
    return img, t


def s10_success():
    img, d = base("提交成功")
    d.ellipse([660, 150, 740, 230], fill=GREEN)
    d.text((682, 168), "✓", font=font(44, True), fill=(255, 255, 255))
    d.text((610, 258), "提交成功", font=font(34, True), fill=DARK)
    d.text((520, 330), "报销单号：BX-20261218-0042", font=font(20), fill=DARK)
    d.text((560, 372), "当前状态：审批中（直属上级）", font=font(18), fill=GRAY)
    d.text((500, 412), "预计 3 个工作日内完成审批，结果将通过站内信通知",
           font=font(15), fill=GRAY)
    t = button(d, [600, 470, 820, 526], "查看进度")
    return img, t


GROUND_TRUTH = [
    "在「我的报销」首页点击右上角「+ 新建报销单」",
    "在报销类型下拉菜单中选择「差旅报销」",
    "填写出差事由「上海客户拜访」，出发日期 2026-12-20、返回日期 2026-12-22",
    "向下滚动到费用明细区，点击「+ 添加明细」",
    "在添加明细弹窗中选择费用类别「交通费」，金额填 486.50，点击「确定」",
    "再次添加明细：费用类别「住宿费」，金额 620.00，点击「确定」",
    "在文件选择窗口中选择 invoice-486.pdf 并点击「打开」上传附件",
    "返回报销单页面核对合计 ¥1,106.50，点击「提交审批」",
    "在确认弹窗中点击「确认提交」",
    "提交成功，单号 BX-20261218-0042，状态审批中，点击「查看进度」",
]


def main():
    frames_dir = ROOT / "examples" / "hard_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("f*.png"):
        old.unlink()
    seq: list[Image.Image] = []

    def hold(img, target, seconds=2.0, prev=(700, 400)):
        move = int(0.7 * FPS)
        for i in range(move):
            f = img.copy()
            x = int(prev[0] + (target[0] - prev[0]) * (i + 1) / move)
            y = int(prev[1] + (target[1] - prev[1]) * (i + 1) / move)
            cursor(f, x, y)
            seq.append(f)
        for i in range(int(seconds * FPS)):
            f = img.copy()
            cursor(f, target[0], target[1], click=(i in (2, 3)))
            seq.append(f)
        return target

    prev = (700, 400)
    img, t = s1_home(); prev = hold(img, t, prev=prev)
    img, t = s2_dropdown(); prev = hold(img, t, prev=prev)
    # incremental typing: partial then full text on the same screen
    img, t = s3_form("上海客户"); prev = hold(img, t, seconds=1.0, prev=prev)
    img, t = s3_form(); prev = hold(img, t, seconds=1.4, prev=prev)
    # scrolling transition: content slides up over ~1.2s
    top, _ = s3_form()
    bottom, t = s4_scrolled()
    for i in range(int(1.2 * FPS)):
        off = int((i + 1) / (1.2 * FPS) * 420)
        f = Image.new("RGB", (W, H), BG)
        f.paste(top, (0, -off))
        f.paste(bottom.crop((0, 64, W, H)), (0, H - off))
        cursor(f, 760, 420)
        seq.append(f)
    prev = hold(bottom, t, prev=(760, 420))
    img, t = s5_modal("交通费", "486.50"); prev = hold(img, t, prev=prev)
    img, t = s4_scrolled(rows=[["交通费", "高铁二等座", "¥ 486.50", "已添加"]])
    prev = hold(img, (1130, 108), seconds=1.2, prev=prev)
    img, t = s5_modal("住宿费", "620.00"); prev = hold(img, t, prev=prev)
    img, t = s7_filepicker(); prev = hold(img, t, prev=prev)
    img, t = s8_back(); prev = hold(img, t, prev=prev)
    img, t = s9_confirm(); prev = hold(img, t, prev=prev)
    img, t = s10_success(); prev = hold(img, t, seconds=2.4, prev=prev)

    for n, f in enumerate(seq):
        f.save(frames_dir / f"f{n:04d}.png")
    out = ROOT / "examples" / "hard.mp4"
    # heavy compression + slight blur: simulate a real-world recording
    subprocess.run(
        ["ffmpeg", "-y", "-framerate", str(FPS),
         "-i", str(frames_dir / "f%04d.png"),
         "-vf", "gblur=sigma=0.6", "-c:v", "libx264", "-crf", "34",
         "-pix_fmt", "yuv420p", str(out)],
        check=True, capture_output=True)
    (ROOT / "examples" / "hard_ground_truth.json").write_text(
        json.dumps({"scenario": "报销系统提交差旅报销（高难：滚动/弹窗/下拉/小字/多窗口/压缩）",
                    "steps": GROUND_TRUTH}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(f"wrote {out} ({len(seq)} frames, {len(seq) / FPS:.1f}s)")


if __name__ == "__main__":
    main()
