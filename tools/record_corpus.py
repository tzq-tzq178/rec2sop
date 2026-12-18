#!/usr/bin/env python3
"""Record scripted real-app captures for evaluation corpus.

Builds a real Tk desktop app (real widgets, real rendering, visible
cursor, typed input) under Xvfb and records it with ffmpeg x11grab.
This is NOT a human recording and NOT a simulated slideshow: the UI
is a live application reacting to real widget events. The scripted
action log doubles as the gold SOP. Label it honestly as
"scripted real-app capture" wherever results are reported.

Usage (needs DISPLAY, e.g. under Xvfb):
    Xvfb :99 -screen 0 1280x720x24 &
    DISPLAY=:99 python3 tools/record_corpus.py evaluation/corpus
"""
from __future__ import annotations
import json
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path

FONT = ("Noto Serif CJK SC", 14)
FONT_B = ("Noto Serif CJK SC", 16, "bold")
SPEED = float(__import__("os").environ.get("REC2SOP_REC_SPEED", "1"))

_REC_T0: float | None = None  # wall clock when ffmpeg recording started


def rec_now() -> float | None:
    """Seconds into the recording, or None outside record()."""
    return None if _REC_T0 is None else round(time.time() - _REC_T0, 2)


class Gold(list):
    """Gold step list that stamps each step with its recording time.

    Scenarios append a step right after performing it, so append time
    is the step's evidence anchor (``timestamp_s``) for
    ``rec2sop eval`` screenshot matching. A step dict that already
    carries ``timestamp_s`` (captured earlier, e.g. a click whose
    confirmation dialog completes later) keeps its own stamp.
    """

    def append(self, step: dict) -> None:
        ts = rec_now()
        if ts is not None and step.get("timestamp_s") is None:
            step = {**step, "timestamp_s": ts}
        super().append(step)


def pause(root, seconds: float) -> None:
    end = time.time() + seconds / SPEED
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def move_to(root, widget, seconds: float = 0.7) -> None:
    root.update_idletasks()
    x = widget.winfo_rootx() + widget.winfo_width() // 2
    y = widget.winfo_rooty() + widget.winfo_height() // 2
    steps = max(8, int(seconds * 20 / SPEED))
    sx, sy = root.winfo_pointerxy()
    for i in range(1, steps + 1):
        cx = int(sx + (x - sx) * i / steps)
        cy = int(sy + (y - sy) * i / steps)
        root.event_generate("<Motion>", warp=True, x=cx, y=cy)
        root.update()
        time.sleep(0.05 / SPEED)


def click(root, widget) -> None:
    move_to(root, widget)
    widget.event_generate("<ButtonPress-1>")
    pause(root, 0.15)
    widget.event_generate("<ButtonRelease-1>")
    root.update()
    pause(root, 0.5)


def type_into(root, entry, text: str) -> None:
    click(root, entry)
    entry.focus_set()
    for ch in text:
        entry.insert(tk.END, ch)
        root.update()
        time.sleep(0.09 / SPEED)
    pause(root, 0.4)


def frame(root, title: str) -> tk.Frame:
    for w in root.winfo_children():
        w.destroy()
    tk.Label(root, text=title, font=FONT_B).pack(pady=18)
    f = tk.Frame(root)
    f.pack(padx=340, fill="x")
    return f


def row(parent, label: str) -> tk.Frame:
    f = tk.Frame(parent)
    f.pack(fill="x", pady=8)
    tk.Label(f, text=label, font=FONT, width=12, anchor="w").pack(side="left")
    return f


def scenario_expense(root) -> list[dict]:
    gold = Gold()
    f = frame(root, "费用报销申请")
    name = tk.Entry(row(f, "申请人"), font=FONT, width=28)
    name.pack(side="left")
    amount = tk.Entry(row(f, "报销金额"), font=FONT, width=28)
    amount.pack(side="left")
    cat = tk.StringVar(value="交通")
    menu = tk.OptionMenu(row(f, "费用类别"), cat, "交通", "餐饮", "住宿", "办公用品")
    menu.config(font=FONT)
    menu.pack(side="left")
    reason = tk.Entry(row(f, "事由说明"), font=FONT, width=28)
    reason.pack(side="left")
    status = tk.Label(root, text="", font=FONT, fg="green")
    submit = tk.Button(root, text="提交申请", font=FONT_B, width=16,
                       command=lambda: status.config(
                           text=f"提交成功：{name.get()} 报销 {amount.get()} 元（{cat.get()}），单号 BX-2026-0417"))
    submit.pack(pady=16)
    status.pack()
    pause(root, 1.2)
    type_into(root, name, "张小明")
    gold.append({"title": "填写申请人姓名", "detail": "在申请人输入框中填写张小明"})
    type_into(root, amount, "386.50")
    gold.append({"title": "填写报销金额", "detail": "在报销金额输入框中填写 386.50"})
    click(root, menu)
    pause(root, 0.8)
    # OptionMenu popup: choose 餐饮 via keyboard-free menu invoke
    menu["menu"].invoke(1)
    root.update()
    pause(root, 0.8)
    gold.append({"title": "选择费用类别为餐饮", "detail": "打开费用类别下拉菜单，选择餐饮"})
    type_into(root, reason, "客户拜访午餐")
    gold.append({"title": "填写事由说明", "detail": "在事由说明输入框中填写客户拜访午餐"})
    click(root, submit)
    gold.append({"title": "点击提交申请并确认成功", "detail": "点击提交申请按钮，页面显示提交成功和单号 BX-2026-0417"})
    pause(root, 1.5)
    return gold


def scenario_meeting(root) -> list[dict]:
    gold = Gold()
    f = frame(root, "会议室预订")
    title = tk.Entry(row(f, "会议主题"), font=FONT, width=30)
    title.pack(side="left")
    date = tk.Entry(row(f, "会议日期"), font=FONT, width=30)
    date.pack(side="left")
    room = tk.StringVar(value="3号会议室")
    rf = row(f, "选择会议室")
    radios = {}
    for r in ("1号会议室", "2号会议室", "3号会议室"):
        rb = tk.Radiobutton(rf, text=r, variable=room, value=r, font=FONT)
        rb.pack(side="left")
        radios[r] = rb
    people = tk.Spinbox(row(f, "参会人数"), from_=1, to=30, font=FONT, width=8)
    people.pack(side="left")
    result = tk.Label(root, text="", font=FONT, fg="green")
    book = tk.Button(root, text="确认预订", font=FONT_B, width=16,
                     command=lambda: result.config(
                         text=f"预订成功：{date.get()} {room.get()}《{title.get()}》{people.get()}人"))
    book.pack(pady=16)
    result.pack()
    pause(root, 1.2)
    type_into(root, title, "季度复盘会")
    gold.append({"title": "填写会议主题", "detail": "在会议主题输入框中填写季度复盘会"})
    type_into(root, date, "2026-12-22")
    gold.append({"title": "填写会议日期", "detail": "在会议日期输入框中填写 2026-12-22"})
    click(root, radios["2号会议室"])
    gold.append({"title": "选择2号会议室", "detail": "点击2号会议室单选按钮"})
    click(root, people)
    people.delete(0, tk.END)
    people.insert(0, "8")
    root.update()
    pause(root, 0.6)
    gold.append({"title": "设置参会人数为8人", "detail": "将参会人数设置为 8"})
    click(root, book)
    gold.append({"title": "点击确认预订并确认成功", "detail": "点击确认预订按钮，页面显示预订成功信息"})
    pause(root, 1.5)
    return gold


def scenario_settings(root) -> list[dict]:
    gold = Gold()
    f = frame(root, "通知与显示设置")
    notify = tk.BooleanVar(value=False)
    cb = tk.Checkbutton(f, text="开启消息通知", variable=notify, font=FONT)
    cb.pack(anchor="w", pady=8)
    theme = tk.StringVar(value="浅色")
    tf = row(f, "界面主题")
    radios = {}
    for t in ("浅色", "深色"):
        rb = tk.Radiobutton(tf, text=t, variable=theme, value=t, font=FONT)
        rb.pack(side="left")
        radios[t] = rb
    size = tk.Scale(f, from_=12, to=24, orient="horizontal", font=FONT,
                    label="字体大小", length=320)
    size.set(14)
    size.pack(anchor="w", pady=8)
    status = tk.Label(root, text="", font=FONT, fg="green")
    save = tk.Button(root, text="保存设置", font=FONT_B, width=16,
                     command=lambda: status.config(
                         text=f"设置已保存：通知{'开启' if notify.get() else '关闭'}，{theme.get()}主题，字体{size.get()}号"))
    save.pack(pady=16)
    status.pack()
    pause(root, 1.2)
    click(root, cb)
    gold.append({"title": "开启消息通知", "detail": "勾选开启消息通知复选框"})
    click(root, radios["深色"])
    gold.append({"title": "切换界面主题为深色", "detail": "点击深色主题单选按钮"})
    move_to(root, size)
    size.set(18)
    root.update()
    pause(root, 0.8)
    gold.append({"title": "将字体大小调到18号", "detail": "拖动字体大小滑杆到 18"})
    click(root, save)
    gold.append({"title": "点击保存设置并确认", "detail": "点击保存设置按钮，页面显示设置已保存"})
    pause(root, 1.5)
    return gold


def scenario_leave(root) -> list[dict]:
    """Two-page wizard: page navigation is the pattern under test."""
    gold = Gold()
    f = frame(root, "请假申请（第1步/共2步）")
    kind = tk.StringVar(value="事假")
    menu = tk.OptionMenu(row(f, "请假类型"), kind, "事假", "病假", "年假", "调休")
    menu.config(font=FONT)
    menu.pack(side="left")
    start = tk.Entry(row(f, "开始日期"), font=FONT, width=28)
    start.pack(side="left")
    end = tk.Entry(row(f, "结束日期"), font=FONT, width=28)
    end.pack(side="left")
    nxt = tk.Button(root, text="下一步", font=FONT_B, width=16)
    nxt.pack(pady=16)
    pause(root, 1.2)
    click(root, menu)
    pause(root, 0.8)
    menu["menu"].invoke(2)  # 年假
    root.update()
    pause(root, 0.8)
    gold.append({"title": "选择请假类型为年假",
                 "detail": "打开请假类型下拉菜单，选择年假"})
    type_into(root, start, "2026-12-28")
    gold.append({"title": "填写开始日期",
                 "detail": "在开始日期输入框中填写 2026-12-28"})
    type_into(root, end, "2026-12-30")
    gold.append({"title": "填写结束日期",
                 "detail": "在结束日期输入框中填写 2026-12-30"})
    # page 2 (rebuild the whole window, like a real wizard)
    click(root, nxt)
    next_step = {"title": "点击下一步进入第二页",
                 "detail": "点击下一步按钮，进入请假申请第2步",
                 "timestamp_s": rec_now()}
    f2 = frame(root, "请假申请（第2步/共2步）")
    reason = tk.Entry(row(f2, "请假事由"), font=FONT, width=28)
    reason.pack(side="left")
    handover = tk.Entry(row(f2, "工作交接人"), font=FONT, width=28)
    handover.pack(side="left")
    status = tk.Label(root, text="", font=FONT, fg="green")
    submit = tk.Button(root, text="提交请假", font=FONT_B, width=16,
                       command=lambda: status.config(
                           text=f"请假提交成功：{kind.get()} 2026-12-28至2026-12-30，"
                                f"交接人{handover.get()}，单号 QJ-2026-0093"))
    submit.pack(pady=16)
    status.pack()
    pause(root, 1.0)
    gold.append(next_step)
    type_into(root, reason, "回家探亲")
    gold.append({"title": "填写请假事由",
                 "detail": "在请假事由输入框中填写回家探亲"})
    type_into(root, handover, "李娜")
    gold.append({"title": "填写工作交接人",
                 "detail": "在工作交接人输入框中填写李娜"})
    click(root, submit)
    gold.append({"title": "点击提交请假并确认成功",
                 "detail": "点击提交请假按钮，页面显示请假提交成功和单号 QJ-2026-0093"})
    pause(root, 1.5)
    return gold


def scenario_inventory(root) -> list[dict]:
    """Search + filter + select-from-list: results list appears."""
    gold = Gold()
    items = ["无线鼠标 M220（库存 42）", "机械键盘 K87（库存 17）",
             "无线耳机 AirPods（库存 8）", "显示器支架（库存 25）",
             "USB-C 扩展坞（库存 31）"]
    f = frame(root, "库存查询")
    kw = tk.Entry(row(f, "搜索关键词"), font=FONT, width=28)
    kw.pack(side="left")
    lst = tk.Listbox(f, font=FONT, width=44, height=6)
    lst.pack(pady=10)
    detail = tk.Label(root, text="", font=FONT, fg="green")
    def do_search():
        q = kw.get().strip()
        lst.delete(0, tk.END)
        for it in items:
            if q in it:
                lst.insert(tk.END, it)
        detail.config(text=f"共找到 {lst.size()} 件商品")
    search = tk.Button(root, text="查询", font=FONT_B, width=16,
                       command=do_search)
    search.pack(pady=8)
    detail.pack()
    pause(root, 1.2)
    type_into(root, kw, "无线")
    gold.append({"title": "输入搜索关键词无线",
                 "detail": "在搜索关键词输入框中填写无线"})
    click(root, search)
    pause(root, 0.8)
    gold.append({"title": "点击查询查看结果",
                 "detail": "点击查询按钮，列表显示2件无线商品"})
    # select first result
    lst.selection_set(0)
    lst.event_generate("<<ListboxSelect>>")
    root.update()
    move_to(root, lst)
    pause(root, 0.6)
    detail.config(text="已选中：无线鼠标 M220，库存 42 件，仓位 A-03")
    root.update()
    pause(root, 0.8)
    gold.append({"title": "选中无线鼠标查看详情",
                 "detail": "点击列表中的无线鼠标 M220，页面显示库存42件和仓位 A-03"})
    pause(root, 1.2)
    return gold


def scenario_todo(root) -> list[dict]:
    """Add item, then delete with a confirmation dialog (modal)."""
    gold = Gold()
    f = frame(root, "任务管理")
    new = tk.Entry(row(f, "新任务"), font=FONT, width=28)
    new.pack(side="left")
    lst = tk.Listbox(f, font=FONT, width=44, height=6)
    for t in ("整理周报", "预订机票", "更新文档"):
        lst.insert(tk.END, t)
    lst.pack(pady=10)
    status = tk.Label(root, text="", font=FONT, fg="green")
    def do_add():
        if new.get().strip():
            lst.insert(tk.END, new.get().strip())
            status.config(text=f"已添加任务：{new.get().strip()}")
            new.delete(0, tk.END)
    add = tk.Button(root, text="添加任务", font=FONT_B, width=16,
                    command=do_add)
    add.pack(pady=6)
    def do_delete():
        sel = lst.curselection()
        if not sel:
            return
        name = lst.get(sel[0])
        dlg = tk.Toplevel(root)
        dlg.title("确认删除")
        dlg.geometry("520x220+380+250")
        tk.Label(dlg, text=f"确定要删除任务「{name}」吗？",
                 font=FONT).pack(pady=24)
        def confirm():
            lst.delete(sel[0])
            status.config(text=f"已删除任务：{name}")
            dlg.destroy()
        ok = tk.Button(dlg, text="确认删除", font=FONT_B, width=14,
                       command=confirm)
        ok.pack(side="left", padx=40, pady=10)
        tk.Button(dlg, text="取消", font=FONT, width=14,
                  command=dlg.destroy).pack(side="right", padx=40, pady=10)
        dlg.update()
        pause(root, 1.0)
        click(root, ok)
    delete = tk.Button(root, text="删除选中任务", font=FONT_B, width=16,
                       command=do_delete)
    delete.pack(pady=6)
    status.pack()
    pause(root, 1.2)
    type_into(root, new, "提交季度预算")
    gold.append({"title": "输入新任务提交季度预算",
                 "detail": "在新任务输入框中填写提交季度预算"})
    click(root, add)
    pause(root, 0.8)
    gold.append({"title": "点击添加任务",
                 "detail": "点击添加任务按钮，新任务出现在列表中"})
    lst.selection_set(1)  # 预订机票
    lst.event_generate("<<ListboxSelect>>")
    root.update()
    move_to(root, lst)
    pause(root, 0.8)
    gold.append({"title": "选中预订机票任务",
                 "detail": "点击列表中的预订机票任务将其选中"})
    delete_step = {"title": "点击删除选中任务",
                   "detail": "点击删除选中任务按钮，弹出确认删除对话框",
                   "timestamp_s": rec_now()}
    click(root, delete)  # opens dialog and confirms inside do_delete
    pause(root, 0.8)
    gold.append(delete_step)
    gold.append({"title": "在对话框中确认删除",
                 "detail": "点击确认删除按钮，预订机票从列表中消失"})
    pause(root, 1.5)
    return gold


SCENARIOS = {"expense": scenario_expense, "meeting": scenario_meeting,
             "settings": scenario_settings, "leave": scenario_leave,
             "inventory": scenario_inventory, "todo": scenario_todo}


def record(name: str, fn, outdir: Path) -> None:
    global _REC_T0
    root = tk.Tk()
    root.title("办公助手")
    root.geometry("1280x720+0+0")
    root.update()
    video = outdir / f"{name}.mp4"
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-f", "x11grab", "-framerate", "15",
         "-video_size", "1280x720", "-i", ":99",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23",
         str(video)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _REC_T0 = time.time()
    time.sleep(0.8)
    try:
        gold = fn(root)
    finally:
        proc.send_signal(2)
        proc.wait(timeout=30)
        root.destroy()
    (outdir / f"{name}.gold.json").write_text(
        json.dumps({"source": "scripted real-app capture (Tk desktop "
                              "app under Xvfb, x11grab)",
                    "anchor_source": "exact: stamped by Gold.append "
                                     "at action completion, seconds "
                                     "from ffmpeg start",
                    "steps": list(gold)}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(f"{name}: {video} gold={len(gold)} steps")


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "evaluation/corpus")
    out.mkdir(parents=True, exist_ok=True)
    names = sys.argv[2:] or list(SCENARIOS)
    for n in names:
        record(n, SCENARIOS[n], out)
