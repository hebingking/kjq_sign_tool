"""库街区签到工具 v2 — 多账户 Tkinter GUI.

支持系统托盘：关闭可最小化到托盘后台运行。
"""
from __future__ import annotations

import os
import sys
import threading
import time
import uuid
import tkinter as tk
from tkinter import messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import app_dir, config_path, load_config, save_config
from login import sdk_login
from models import Account, AppConfig, current_month
import client
from actions import (
    find_user_default_role,
    get_total_gold,
    init_sign_in_v2,
    makeup_sign_until_clear,
    role_sign_state,
)
from runner import run_for_accounts
from scheduler import AutoScheduler

try:
    import pystray
    from PIL import Image, ImageDraw, ImageFont

    _HAS_TRAY = True
except Exception:
    pystray = None  # type: ignore
    _HAS_TRAY = False

APP_TITLE = "库街区签到工具 v2（多账户·测试）"
TRAY_TOOLTIP = "库街区签到工具"
# 同一账号掉线强提醒的最小间隔（秒）：窗口内的重复检测只写日志
OFFLINE_ALERT_SEC = 600


def _make_tray_image():
    """简单托盘图标：绿底 + 白字「签」."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(30, 160, 90, 255))
    try:
        font = ImageFont.truetype("msyh.ttc", 36)
    except Exception:
        try:
            font = ImageFont.truetype("arial.ttf", 36)
        except Exception:
            font = ImageFont.load_default()
    text = "签"
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((64 - tw) / 2, (64 - th) / 2 - 2), text, fill=(255, 255, 255, 255), font=font)
    return img


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1020x960")
        self.minsize(980, 860)
        self.log_file = os.path.join(app_dir(), "run.log")

        self.cfg: AppConfig = load_config()
        for _acc in self.cfg.accounts:
            _acc.fill_empty_business_defaults()
        self._current_id: str | None = None
        self._batch_stop = False
        self._loading = False
        self._quitting = False
        self._tray = None
        self._tray_thread: threading.Thread | None = None
        self.scheduler = AutoScheduler(self._get_cfg, self._log, self._save_silent)
        # 掉线弹窗：同一账号 10 分钟内只弹一次，避免一次执行里每个接口都弹
        self._offline_notified: dict[str, float] = {}
        client.set_auth_fail_callback(self._on_auth_fail)

        self._build_ui()
        self._reload_list()
        if self.cfg.accounts:
            self._select_account(self.cfg.accounts[0].id)
        self._log(f"配置文件: {config_path()}")
        self._log(
            f"reqMonth 策略: 未锁定账号一律取当前月({current_month()})，仅勾选「锁定月份」才用指定值"
        )
        self._log("登录说明：请在手机上接收短信验证码，本工具不会发送验证码。")
        if _HAS_TRAY:
            self._start_tray()
            self._log("系统托盘已就绪：关闭窗口可选「最小化到托盘」")
        else:
            self._log("未安装 pystray，仅支持任务栏最小化")

        if self.cfg.auto_enabled:
            self.auto_var.set(True)
            self.scheduler.start()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if not hasattr(self, "_quitting"):
            self._quitting = False
        if not hasattr(self, "_tray"):
            self._tray = None
        # 托盘回调通过 self.after 回主线程，无需额外轮询
    # ---------- data helpers ----------
    def _get_cfg(self) -> AppConfig:
        return self.cfg

    def _save_silent(self) -> None:
        try:
            self._pull_form_to_cfg()
            save_config(self.cfg)
        except Exception:
            pass

    def _current(self) -> Account | None:
        if not self._current_id:
            return None
        for a in self.cfg.accounts:
            if a.id == self._current_id:
                return a
        return None

    def _log(self, msg: str) -> None:
        from datetime import datetime

        ts = datetime.now().strftime("%H:%M:%S")
        line = f"{ts}  {msg}\n"
        # 始终写入文件，界面异常时也能查看
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass

        def _append() -> None:
            if not self.winfo_exists():
                return
            if not hasattr(self, "log_text"):
                return
            self.log_text.configure(state="normal")
            self.log_text.insert(tk.END, line)
            self.log_text.see(tk.END)
            self.log_text.configure(state="disabled")

        try:
            self.after(0, _append)
        except Exception:
            pass

    # ---------- UI ----------
    def _build_ui(self) -> None:
        top = ttk.Frame(self, padding=8)
        top.pack(fill=tk.X)
        ttk.Label(top, text=APP_TITLE, font=("", 12, "bold")).pack(side=tk.LEFT)
        # 主动执行：固定在顶部，避免窗口较矮时看不到
        self.btn_run_now = ttk.Button(
            top, text="立即签到（主动执行）", command=self._on_run_now
        )
        self.btn_run_now.pack(side=tk.RIGHT, padx=4)
        ttk.Button(
            top, text="补签当前账号", command=self._on_makeup_current
        ).pack(side=tk.RIGHT, padx=4)
        ttk.Button(top, text="最小化到托盘", command=self._on_minimize_bg).pack(side=tk.RIGHT, padx=4)
        ttk.Button(top, text="停止自动", command=self._on_stop_auto).pack(side=tk.RIGHT, padx=4)
        ttk.Button(top, text="保存配置", command=self._on_save).pack(side=tk.RIGHT, padx=4)
        ttk.Button(top, text="重新加载", command=self._on_reload).pack(side=tk.RIGHT, padx=4)

        main = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        main.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 2))

        # left: account list
        left = ttk.Frame(main, padding=4)
        main.add(left, weight=1)
        ttk.Label(left, text="账户列表（勾选=参与执行）").pack(anchor=tk.W)
        self.acc_list = tk.Listbox(left, height=18, exportselection=False)
        self.acc_list.pack(fill=tk.BOTH, expand=True, pady=4)
        self.acc_list.bind("<<ListboxSelect>>", self._on_list_select)

        btns = ttk.Frame(left)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="添加", command=self._add_account).pack(side=tk.LEFT, padx=2)
        ttk.Button(btns, text="删除", command=self._del_account).pack(side=tk.LEFT, padx=2)
        ttk.Button(btns, text="全选", command=lambda: self._set_all_selected(True)).pack(side=tk.LEFT, padx=2)
        ttk.Button(btns, text="全不选", command=lambda: self._set_all_selected(False)).pack(side=tk.LEFT, padx=2)

        self.sel_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            left,
            text="将当前账户标记为「参与执行」",
            variable=self.sel_var,
            command=self._on_selected_toggle,
        ).pack(anchor=tk.W, pady=4)

        # right: detail + tasks + auto + log
        right = ttk.Frame(main, padding=4)
        main.add(right, weight=3)

        form = ttk.LabelFrame(right, text="当前账户", padding=8)
        form.pack(fill=tk.X)

        self.var_name = tk.StringVar()
        self.var_token = tk.StringVar()
        self.var_cookie = tk.StringVar()
        self.var_mobile = tk.StringVar()
        self.var_sms = tk.StringVar()
        self.var_dev = tk.StringVar()
        self.var_distinct = tk.StringVar()
        self.var_uid = tk.StringVar()
        self.var_gsign = tk.StringVar()
        self.var_grole = tk.StringVar()
        self.var_server = tk.StringVar()
        self.var_role = tk.StringVar()
        self.var_month = tk.StringVar()
        self.var_month_lock = tk.BooleanVar(value=False)
        self.var_gold = tk.StringVar(value="（未查询）")

        def row(r: int, label: str, var: tk.StringVar, width: int = 48) -> ttk.Entry:
            ttk.Label(form, text=label, width=12).grid(row=r, column=0, sticky=tk.W, pady=2)
            e = ttk.Entry(form, textvariable=var, width=width)
            e.grid(row=r, column=1, columnspan=3, sticky=tk.EW, pady=2)
            return e

        form.columnconfigure(1, weight=1)
        row(0, "名称", self.var_name, 36)
        row(1, "Token", self.var_token)
        row(2, "Cookie", self.var_cookie)
        ttk.Label(form, text="Cookie 可空；有 token 即可尝试调用").grid(row=2, column=4, sticky=tk.W)

        ttk.Separator(form).grid(row=3, column=0, columnspan=5, sticky="ew", pady=6)
        ttk.Label(form, text="登录（手机收短信后填验证码）", font=("", 10, "bold")).grid(
            row=4, column=0, columnspan=4, sticky=tk.W
        )
        row(5, "手机号", self.var_mobile, 24)
        row(6, "验证码", self.var_sms, 24)
        row(7, "devCode", self.var_dev)
        ttk.Button(form, text="登录并写入Token", command=self._on_login).grid(row=6, column=4, padx=4)
        ttk.Label(form, text="不在本工具发送验证码，请用手机接收短信").grid(
            row=8, column=0, columnspan=5, sticky=tk.W
        )

        ttk.Separator(form).grid(row=9, column=0, columnspan=5, sticky="ew", pady=6)
        ttk.Label(form, text="业务参数", font=("", 10, "bold")).grid(row=10, column=0, columnspan=4, sticky=tk.W)
        row(11, "userId", self.var_uid, 20)
        row(12, "gameId签到", self.var_gsign, 12)
        row(13, "gameId角色", self.var_grole, 12)
        row(14, "serverId", self.var_server)
        row(15, "roleId", self.var_role, 20)
        ttk.Button(form, text="获取roleId", command=self._on_fetch_role).grid(
            row=15, column=2, sticky=tk.W, padx=4
        )
        ttk.Label(form, text="调用 findUserDefaultRole").grid(row=15, column=3, columnspan=2, sticky=tk.W)
        ttk.Label(form, text="reqMonth", width=12).grid(row=16, column=0, sticky=tk.W, pady=2)
        month_box = ttk.Frame(form)
        month_box.grid(row=16, column=1, sticky=tk.W, pady=2)
        self.month_entry = ttk.Entry(month_box, textvariable=self.var_month, width=6)
        self.month_entry.pack(side=tk.LEFT)
        ttk.Checkbutton(
            month_box,
            text="锁定月份（补签用）",
            variable=self.var_month_lock,
            command=self._on_month_lock_toggle,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Label(form, text="不勾选=每次请求取当前月，跨月自动跟随").grid(
            row=16, column=2, columnspan=3, sticky=tk.W
        )
        ttk.Label(form, text="distinct_id").grid(row=17, column=0, sticky=tk.W)
        ttk.Entry(form, textvariable=self.var_distinct, width=48).grid(
            row=17, column=1, columnspan=3, sticky=tk.EW
        )
        # 库洛币余额
        ttk.Label(form, text="库洛币余额", width=12).grid(row=18, column=0, sticky=tk.W, pady=2)
        gold_entry = ttk.Entry(form, textvariable=self.var_gold, width=20)
        gold_entry.grid(row=18, column=1, sticky=tk.W, pady=2)
        ttk.Button(form, text="查询库洛币", command=self._on_query_gold).grid(row=18, column=2, sticky=tk.W, padx=4)
        ttk.Label(form, text="补签需 ≥200（expendGold）").grid(row=18, column=3, columnspan=2, sticky=tk.W)

        # tasks
        tasks = ttk.LabelFrame(right, text="签到项目（勾选才执行）", padding=8)
        tasks.pack(fill=tk.X, pady=6)
        self.var_reward = tk.BooleanVar(value=self.cfg.reward)
        self.var_task = tk.BooleanVar(value=self.cfg.task_center)
        self.var_task_only = tk.BooleanVar(value=self.cfg.task_center_only_query)
        self.var_role_sign = tk.BooleanVar(value=self.cfg.enable_role_sign)
        self.var_makeup = tk.BooleanVar(value=self.cfg.enable_makeup_sign)
        ttk.Checkbutton(
            tasks, text="奖励签到  POST /user/signIn", variable=self.var_reward, command=self._sync_task_vars
        ).pack(anchor=tk.W)
        ttk.Checkbutton(
            tasks,
            text="任务中心签到  查询 getTaskProcess（若未勾选“仅查询”则同时提交签到）",
            variable=self.var_task,
            command=self._sync_task_vars,
        ).pack(anchor=tk.W)
        ttk.Checkbutton(
            tasks,
            text="任务中心仅查询、不重复提交签到",
            variable=self.var_task_only,
            command=self._sync_task_vars,
        ).pack(anchor=tk.W)
        ttk.Checkbutton(
            tasks,
            text="限时签到 / 角色签到 v2  initSignInV2 查询 + POST /encourage/signIn/v2 提交",
            variable=self.var_role_sign,
            command=self._sync_task_vars,
        ).pack(anchor=tk.W)
        ttk.Label(
            tasks,
            text="（两者是同一对接口；initSignInV2 显示今日已签时会自动跳过提交）",
            foreground="#666666",
        ).pack(anchor=tk.W, padx=(22, 0))
        ttk.Checkbutton(
            tasks,
            text="角色补签 repleSigInV2（库洛币≥200 且有漏签时）",
            variable=self.var_makeup,
            command=self._sync_task_vars,
        ).pack(anchor=tk.W)

        # auto —— 分两行，避免接口间隔被挤出窗口
        auto = ttk.LabelFrame(right, text="自动签到", padding=8)
        auto.pack(fill=tk.X, pady=4)
        auto_row1 = ttk.Frame(auto)
        auto_row1.pack(fill=tk.X, pady=(0, 4))
        auto_row2 = ttk.Frame(auto)
        auto_row2.pack(fill=tk.X)

        self.auto_var = tk.BooleanVar(value=self.cfg.auto_enabled)
        ttk.Checkbutton(
            auto_row1, text="启用自动签到", variable=self.auto_var, command=self._on_auto_toggle
        ).pack(side=tk.LEFT)
        ttk.Label(auto_row1, text="时间范围").pack(side=tk.LEFT, padx=(12, 4))
        self.var_start = tk.StringVar(value=self.cfg.auto_start)
        self.var_end = tk.StringVar(value=self.cfg.auto_end)
        ttk.Entry(auto_row1, textvariable=self.var_start, width=8).pack(side=tk.LEFT)
        ttk.Label(auto_row1, text="—").pack(side=tk.LEFT, padx=2)
        ttk.Entry(auto_row1, textvariable=self.var_end, width=8).pack(side=tk.LEFT)
        self.strategy_var = tk.StringVar(value=self.cfg.auto_strategy)
        ttk.Label(auto_row1, text="策略").pack(side=tk.LEFT, padx=(16, 4))
        ttk.Radiobutton(auto_row1, text="窗口内随机", variable=self.strategy_var, value="random").pack(
            side=tk.LEFT
        )
        ttk.Radiobutton(auto_row1, text="窗口开始", variable=self.strategy_var, value="start").pack(
            side=tk.LEFT
        )

        ttk.Label(auto_row2, text="账户间隔秒（多账户之间）").pack(side=tk.LEFT)
        self.var_dmin = tk.StringVar(value=str(self.cfg.delay_min))
        self.var_dmax = tk.StringVar(value=str(self.cfg.delay_max))
        ttk.Entry(auto_row2, textvariable=self.var_dmin, width=5).pack(side=tk.LEFT, padx=(8, 2))
        ttk.Label(auto_row2, text="—").pack(side=tk.LEFT)
        ttk.Entry(auto_row2, textvariable=self.var_dmax, width=5).pack(side=tk.LEFT, padx=(2, 16))

        ttk.Label(auto_row2, text="接口间隔秒（同一账户内每个接口）").pack(side=tk.LEFT)
        self.var_step_min = tk.StringVar(value=str(self.cfg.step_delay_min))
        self.var_step_max = tk.StringVar(value=str(self.cfg.step_delay_max))
        ttk.Entry(auto_row2, textvariable=self.var_step_min, width=5).pack(side=tk.LEFT, padx=(8, 2))
        ttk.Label(auto_row2, text="—").pack(side=tk.LEFT)
        ttk.Entry(auto_row2, textvariable=self.var_step_max, width=5).pack(side=tk.LEFT, padx=2)
        ttk.Label(
            auto_row2, text="例如 2—5 表示随机等待", foreground="#666666"
        ).pack(side=tk.LEFT, padx=(8, 0))

        # 中部仅保留清空日志；立即签到/停止自动只用顶部按钮，避免重复
        act = ttk.Frame(right)
        act.pack(fill=tk.X, pady=4)
        ttk.Button(act, text="清空日志", command=self._clear_log).pack(side=tk.LEFT, padx=4)
        ttk.Label(
            act,
            text="立即签到 / 停止自动 请用窗口右上角按钮",
            foreground="#666666",
        ).pack(side=tk.LEFT, padx=8)

        # 日志：固定在窗口底部，避免被表单挤出视野
        logf = ttk.LabelFrame(self, text=f"日志（同时写入 run.log）", padding=4)
        logf.pack(fill=tk.BOTH, expand=False, padx=8, pady=(2, 8))
        log_body = ttk.Frame(logf)
        log_body.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(log_body, height=18, state="disabled", wrap=tk.WORD)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_sb = ttk.Scrollbar(log_body, command=self.log_text.yview)
        log_sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_text.configure(yscrollcommand=log_sb.set)
        # 底部日志占固定高度（整体窗口更高时日志也更高）
        self.update_idletasks()
        logf.configure(height=280)
        logf.pack_propagate(False)

    def _clear_log(self) -> None:
        if hasattr(self, "log_text"):
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", tk.END)
            self.log_text.configure(state="disabled")
        self._log("日志已清空")

    def _sync_task_vars(self) -> None:
        self.cfg.reward = bool(self.var_reward.get())
        self.cfg.task_center = bool(self.var_task.get())
        self.cfg.task_center_only_query = bool(self.var_task_only.get())
        self.cfg.enable_role_sign = bool(self.var_role_sign.get())
        self.cfg.enable_makeup_sign = bool(self.var_makeup.get())

    def _on_auto_toggle(self) -> None:
        self._pull_form_to_cfg()
        self.cfg.auto_enabled = bool(self.auto_var.get())
        save_config(self.cfg)
        if self.cfg.auto_enabled:
            self.scheduler.start()
        else:
            self.scheduler.stop()

    def _on_stop_auto(self) -> None:
        self.auto_var.set(False)
        self.cfg.auto_enabled = False
        self.scheduler.stop()
        self._batch_stop = True
        self._log("已停止自动/批量")

    # ---------- list ----------
    def _reload_list(self) -> None:
        self.acc_list.delete(0, tk.END)
        for a in self.cfg.accounts:
            mark = "☑" if a.selected else "☐"
            tok = "有Token" if (a.token or "").strip() else "无Token"
            self.acc_list.insert(tk.END, f"{mark} {a.name}  [{tok}]")
        self._refresh_marks()

    def _refresh_marks(self) -> None:
        self.acc_list.delete(0, tk.END)
        for a in self.cfg.accounts:
            mark = "☑" if a.selected else "☐"
            tok = "有Token" if (a.token or "").strip() else "无Token"
            self.acc_list.insert(tk.END, f"{mark} {a.name}  [{tok}]")
        # restore selection highlight
        if self._current_id:
            for i, a in enumerate(self.cfg.accounts):
                if a.id == self._current_id:
                    self.acc_list.selection_clear(0, tk.END)
                    self.acc_list.selection_set(i)
                    break

    def _on_list_select(self, _event=None) -> None:
        sel = self.acc_list.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx < 0 or idx >= len(self.cfg.accounts):
            return
        self._pull_form_to_cfg()
        self._select_account(self.cfg.accounts[idx].id)

    def _select_account(self, acc_id: str) -> None:
        self._current_id = acc_id
        acc = self._current()
        if not acc:
            return
        self._loading = True
        self.var_name.set(acc.name)
        self.var_token.set(acc.token)
        self.var_cookie.set(acc.cookie)
        self.var_mobile.set(acc.mobile)
        self.var_sms.set("")
        self.var_dev.set(acc.dev_code)
        self.var_distinct.set(acc.distinct_id)
        self.var_uid.set(acc.user_id)
        self.var_gsign.set(acc.game_id_sign)
        self.var_grole.set(acc.game_id_role)
        self.var_server.set(acc.server_id)
        self.var_role.set(acc.role_id)
        # 未锁定 → 显示当前月（仅提示，不写回配置）；锁定 → 显示用户指定月份
        locked = bool(getattr(acc, "req_month_locked", False))
        self.var_month_lock.set(locked)
        self.var_month.set((acc.req_month or "").strip() if locked else current_month())
        self.month_entry.state(["!disabled"] if locked else ["disabled"])
        if acc.gold_num:
            self.var_gold.set(acc.gold_num)
        else:
            self.var_gold.set("（未查询）")
        self.sel_var.set(bool(acc.selected))
        self._loading = False
        self._refresh_marks()

    def _pull_form_to_cfg(self) -> None:
        acc = self._current()
        if not acc:
            return
        acc.name = self.var_name.get().strip() or acc.name
        acc.token = self.var_token.get().strip()
        acc.cookie = self.var_cookie.get().strip()
        acc.mobile = self.var_mobile.get().strip()
        acc.dev_code = self.var_dev.get().strip()
        acc.distinct_id = self.var_distinct.get().strip()
        acc.user_id = self.var_uid.get().strip()
        acc.game_id_sign = self.var_gsign.get().strip() or "2"
        acc.game_id_role = self.var_grole.get().strip() or "3"
        acc.server_id = self.var_server.get().strip()
        acc.role_id = self.var_role.get().strip()
        # 只有勾选「锁定月份」才把字面值写进配置；否则一律留空 = 请求时取当前月。
        # 旧逻辑用 mtxt == current_month() 判断自动，跨月后界面停留的旧月份会被当成「账户指定」写死 → 1501。
        if bool(self.var_month_lock.get()):
            acc.req_month = self.var_month.get().strip() or current_month()
            acc.req_month_locked = True
        else:
            acc.req_month = ""
            acc.req_month_locked = False
        # 余额显示区若为数字则同步保存；提示文案不覆盖历史值
        gtxt = self.var_gold.get().strip()
        if gtxt and gtxt.isdigit():
            acc.gold_num = gtxt
        acc.selected = bool(self.sel_var.get())
        self.cfg.reward = bool(self.var_reward.get())
        self.cfg.task_center = bool(self.var_task.get())
        self.cfg.task_center_only_query = bool(self.var_task_only.get())
        if hasattr(self, "var_role_sign"):
            self.cfg.enable_role_sign = bool(self.var_role_sign.get())
            self.cfg.enable_makeup_sign = bool(self.var_makeup.get())
        self.cfg.auto_enabled = bool(self.auto_var.get())
        self.cfg.auto_start = self.var_start.get().strip() or "08:00"
        self.cfg.auto_end = self.var_end.get().strip() or "09:30"
        self.cfg.auto_strategy = self.strategy_var.get()
        try:
            self.cfg.delay_min = max(0, int(self.var_dmin.get() or "3"))
            self.cfg.delay_max = max(self.cfg.delay_min, int(self.var_dmax.get() or "15"))
        except ValueError:
            pass
        try:
            self.cfg.step_delay_min = max(0.0, float(self.var_step_min.get() or "1"))
            self.cfg.step_delay_max = max(self.cfg.step_delay_min, float(self.var_step_max.get() or "3"))
        except ValueError:
            pass

    def _on_selected_toggle(self) -> None:
        acc = self._current()
        if acc:
            acc.selected = bool(self.sel_var.get())
            self._refresh_marks()

    def _on_month_lock_toggle(self) -> None:
        """勾选后才允许手填月份；取消则回到「每次请求取当前月」。"""
        locked = bool(self.var_month_lock.get())
        self.month_entry.state(["!disabled"] if locked else ["disabled"])
        if locked:
            if not self.var_month.get().strip():
                self.var_month.set(current_month())
            self._log(
                f"reqMonth 已锁定：{self.var_month.get().strip()}"
                f"（补签用；与活动月份不符会报 1501）"
            )
        else:
            self.var_month.set(current_month())
            self._log("reqMonth 已恢复自动：每次请求取当前月")

    def _add_account(self) -> None:
        self._pull_form_to_cfg()
        # 新账户带上抓包默认业务参数（token 仍为空，需登录或手填）
        acc = Account(
            id=f"acc_{uuid.uuid4().hex[:8]}",
            name=f"账户{len(self.cfg.accounts)+1}",
            selected=True,
            mobile="13800000000",
            dev_code="436CA9AE005EEBE348CD57783931322456E9017E",
            distinct_id="a5793cd2-a507-49b4-912d-c7bc8f257ed8",
            user_id="28774289",
            game_id_sign="2",
            game_id_role="3",
            server_id="76402e5b20be2c39f095a152090afddc",
            role_id="127114631",
            req_month="",
        )
        self.cfg.accounts.append(acc)
        save_config(self.cfg)
        self._reload_list()
        self._select_account(acc.id)
        self._log(f"已添加 {acc.name}")

    def _del_account(self) -> None:
        acc = self._current()
        if not acc:
            return
        if not messagebox.askyesno("确认", f"删除账户「{acc.name}」？"):
            return
        self.cfg.accounts = [a for a in self.cfg.accounts if a.id != acc.id]
        self._current_id = None
        save_config(self.cfg)
        self._reload_list()
        if self.cfg.accounts:
            self._select_account(self.cfg.accounts[0].id)
        self._log(f"已删除 {acc.name}")

    def _set_all_selected(self, value: bool) -> None:
        for a in self.cfg.accounts:
            a.selected = value
        self.sel_var.set(value)
        self._refresh_marks()
        save_config(self.cfg)

    # ---------- actions ----------
    def _on_save(self) -> None:
        self._pull_form_to_cfg()
        save_config(self.cfg)
        self._refresh_marks()
        self._log(f"已保存 → {config_path()}")

    def _on_reload(self) -> None:
        self.cfg = load_config()
        self.var_reward.set(self.cfg.reward)
        self.var_task.set(self.cfg.task_center)
        self.var_task_only.set(self.cfg.task_center_only_query)
        if hasattr(self, "var_role_sign"):
            self.var_role_sign.set(self.cfg.enable_role_sign)
            self.var_makeup.set(self.cfg.enable_makeup_sign)
        self.auto_var.set(self.cfg.auto_enabled)
        self.var_start.set(self.cfg.auto_start)
        self.var_end.set(self.cfg.auto_end)
        self.strategy_var.set(self.cfg.auto_strategy)
        self.var_dmin.set(str(self.cfg.delay_min))
        self.var_dmax.set(str(self.cfg.delay_max))
        if hasattr(self, "var_step_min"):
            self.var_step_min.set(str(self.cfg.step_delay_min))
            self.var_step_max.set(str(self.cfg.step_delay_max))
        self._reload_list()
        if self.cfg.accounts:
            self._select_account(self.cfg.accounts[0].id)
        self._log("已重新加载配置")

    def _on_fetch_role(self) -> None:
        """POST /user/role/findUserDefaultRole → 回填 roleId（及 serverId 等）."""
        self._pull_form_to_cfg()
        acc = self._current()
        if not acc:
            messagebox.showwarning("提示", "请先选择账户")
            return
        if not (acc.token or "").strip():
            messagebox.showwarning("提示", "该账户没有 Token，无法获取角色")
            return

        def work() -> None:
            ok, msg, picked = find_user_default_role(self.cfg, acc, self._log)

            def done() -> None:
                role_id = (picked or {}).get("roleId") or ""
                if ok and role_id:
                    acc.role_id = role_id
                    self.var_role.set(role_id)
                    sid = (picked or {}).get("serverId") or ""
                    if sid:
                        acc.server_id = sid
                        self.var_server.set(sid)
                    gid = (picked or {}).get("gameId") or ""
                    if gid:
                        acc.game_id_role = str(gid)
                        self.var_grole.set(str(gid))
                    if not acc.user_id:
                        # findUserDefaultRole 响应里未必有 userId，保持原值
                        pass
                    save_config(self.cfg)
                    name = (picked or {}).get("roleName") or ""
                    self._log(
                        f"[{acc.name}] 已写入 roleId={role_id}"
                        + (f" serverId={sid}" if sid else "")
                        + (f" 角色名={name}" if name else "")
                    )
                    messagebox.showinfo("获取roleId", f"roleId={role_id}")
                else:
                    detail = msg
                    keys = (picked or {}).get("raw_keys")
                    if keys:
                        detail = f"{msg}\n响应字段: {keys}"
                    self._log(f"[{acc.name}] 获取roleId失败: {detail}")
                    messagebox.showerror("获取失败", detail)

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _on_query_gold(self) -> None:
        self._pull_form_to_cfg()
        acc = self._current()
        if not acc:
            messagebox.showwarning("提示", "请先选择账户")
            return
        if not (acc.token or "").strip():
            messagebox.showwarning("提示", "该账户没有 Token，无法查询")
            return

        def work() -> None:
            ok, msg, gold = get_total_gold(self.cfg, acc, self._log)

            def done() -> None:
                if ok and gold is not None:
                    from datetime import datetime

                    acc.gold_num = str(gold)
                    acc.gold_updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self.var_gold.set(str(gold))
                    save_config(self.cfg)
                    self._log(f"[{acc.name}] 库洛币余额已保存: {gold}")
                    cost = int(getattr(self.cfg, "makeup_cost_gold", 200) or 200)
                    tip = "足够补签" if gold >= cost else f"不足补签（需≥{cost}）"
                    self._log(f"[{acc.name}] {tip}")
                else:
                    self._log(f"[{acc.name}] 查询库洛币失败: {msg}")
                    messagebox.showerror("查询失败", msg)

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _on_login(self) -> None:
        self._pull_form_to_cfg()
        acc = self._current()
        if not acc:
            messagebox.showwarning("提示", "请先选择账户")
            return
        mobile = self.var_mobile.get().strip()
        code = self.var_sms.get().strip()
        if not mobile or not code:
            messagebox.showwarning("提示", "请填写手机号和手机上收到的验证码")
            return
        acc.mobile = mobile

        def work() -> None:
            ok, msg = sdk_login(self.cfg, acc, mobile, code, self._log)
            def done() -> None:
                if ok:
                    client.clear_offline(acc)
                    self._offline_notified.pop(acc.id, None)
                    self.var_token.set(acc.token)
                    self.var_cookie.set(acc.cookie)
                    self.var_uid.set(acc.user_id)
                    self.var_sms.set("")
                    save_config(self.cfg)
                    self._refresh_marks()
                    messagebox.showinfo("登录", msg)
                else:
                    messagebox.showerror("登录失败", msg)
            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _on_run_now(self) -> None:
        self._pull_form_to_cfg()
        self._batch_stop = False
        self._sync_task_vars()
        client.reset_offline()
        self._offline_notified.clear()
        save_config(self.cfg)
        accounts = list(self.cfg.accounts)

        def work() -> None:
            run_for_accounts(
                self.cfg,
                accounts,
                self._log,
                skip_if_done_today=False,
                stop_flag=lambda: self._batch_stop,
            )
            self.after(0, lambda: (save_config(self.cfg), self._refresh_marks()))

        threading.Thread(target=work, daemon=True).start()
        self._log("立即签到：后台执行中...")

    # ---------- 掉线提示 / 补签 ----------
    def _on_auth_fail(self, acc: Account, msg: str) -> None:
        """接口返回登录失效（code=220）时由后台线程回调，切回主线程提醒。"""
        def show() -> None:
            # 每次都写日志，便于事后对时间线
            self._log(f"[{acc.name}] 账号掉线：{msg}")
            now = time.time()
            last = self._offline_notified.get(acc.id, 0.0)
            if now - last < OFFLINE_ALERT_SEC:
                return  # 窗口内不重复打扰，仅保留日志
            self._offline_notified[acc.id] = now
            self._notify_offline_strong(acc, msg)

        try:
            self.after(0, show)
        except Exception:
            pass

    def _notify_offline_strong(self, acc: Account, msg: str) -> None:
        """声音 + 托盘气泡 + 还原窗口置顶弹窗，尽量避免被忽略。"""
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:
            pass
        try:
            if self._tray is not None and hasattr(self._tray, "notify"):
                self._tray.notify(f"{acc.name}：{msg}", "库街区签到 · 账号掉线")
        except Exception:
            pass
        # 最小化到托盘 / 被其他窗口挡住时，先还原并置顶
        try:
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
        except Exception:
            pass
        try:
            messagebox.showwarning(
                "账号掉线",
                f"账号「{acc.name}」登录已失效：\n{msg}\n\n"
                "请重新登录该账号（或用新 Token 覆盖）后再执行。",
            )
        finally:
            try:
                self.attributes("-topmost", False)
            except Exception:
                pass

    def _on_makeup_current(self) -> None:
        """对左侧选中的账户执行补签：先查漏签与余额，确认后再补。"""
        self._pull_form_to_cfg()
        acc = self._current()
        if not acc:
            messagebox.showwarning("提示", "请先在左侧账户列表选择一个账户")
            return
        if not (acc.token or "").strip():
            messagebox.showwarning("提示", f"「{acc.name}」没有 Token，无法补签")
            return
        client.reset_offline()
        self._offline_notified.clear()
        self._log(f"[{acc.name}] 补签：查询漏签状态…")

        def work() -> None:
            ok, msg, data = init_sign_in_v2(self.cfg, acc, self._log)
            if not ok:
                self.after(0, lambda: messagebox.showerror("补签", f"查询漏签状态失败：{msg}"))
                return
            state = role_sign_state(data)
            ok_g, _msg_g, gold = get_total_gold(self.cfg, acc, self._log)
            self.after(0, lambda: self._confirm_makeup(acc, state, gold))

        threading.Thread(target=work, daemon=True).start()

    def _confirm_makeup(self, acc: Account, state: dict, gold: int | None) -> None:
        omission = int(state.get("omission") or 0)
        cost = int(state.get("expend") or getattr(self.cfg, "makeup_cost_gold", 200) or 200)
        if omission <= 0:
            messagebox.showinfo(
                "补签",
                f"账号「{acc.name}」当前没有漏签，无需补签。",
            )
            return
        if gold is not None and gold < cost:
            messagebox.showwarning(
                "库洛币不足",
                f"账号「{acc.name}」漏签 {omission} 天，单次补签需 {cost} 库洛币，"
                f"当前余额 {gold}，无法补签。",
            )
            return
        total = cost * omission
        bal = "未知" if gold is None else str(gold)
        if not messagebox.askyesno(
            "确认补签",
            f"账号「{acc.name}」\n"
            f"漏签 {omission} 天\n"
            f"单次消耗 {cost} 库洛币（最多合计 {total}）\n"
            f"当前余额 {bal}\n\n确认执行补签？",
        ):
            self._log(f"[{acc.name}] 补签：已取消")
            return
        self._log(f"[{acc.name}] 补签：开始（漏签 {omission} 天，单次 {cost} 币）")

        def work() -> None:
            res = makeup_sign_until_clear(
                self.cfg, acc, self._log, start_omission=omission
            )
            ok_g, _m, gold2 = get_total_gold(self.cfg, acc, self._log)

            def done() -> None:
                text = str(res.get("detail") or "")
                self._log(f"[{acc.name}] 补签结果：{text}")
                if ok_g and gold2 is not None:
                    acc.gold_num = str(gold2)
                    self.var_gold.set(str(gold2))
                    save_config(self.cfg)
                    text = f"{text}\n\n当前库洛币余额：{gold2}"
                if res.get("ok"):
                    messagebox.showinfo("补签结果", f"账号「{acc.name}」\n{text}")
                else:
                    messagebox.showerror("补签失败", f"账号「{acc.name}」\n{text}")

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    # ---------- tray ----------
    def _start_tray(self) -> None:
        if not _HAS_TRAY:
            return
        try:
            image = _make_tray_image()
            menu = pystray.Menu(
                pystray.MenuItem("显示主窗口", self._tray_show, default=True),
                pystray.MenuItem("立即签到", self._tray_run_now),
                pystray.MenuItem("停止自动签到", self._tray_stop_auto),
                pystray.MenuItem("退出程序", self._tray_quit),
            )
            self._tray = pystray.Icon("kjq_sign_tool", image, TRAY_TOOLTIP, menu)
            t = threading.Thread(target=self._tray.run, name="kjq-tray", daemon=True)
            self._tray_thread = t
            t.start()
        except Exception as e:
            self._tray = None
            self._log(f"托盘启动失败: {e}")

    def _tray_show(self, icon=None, item=None) -> None:
        def _do() -> None:
            if getattr(self, "_quitting", False):
                return
            self.deiconify()
            self.lift()
            try:
                self.focus_force()
                self.attributes("-topmost", True)
                self.after(200, lambda: self.attributes("-topmost", False))
            except Exception:
                pass
            self._log("已从托盘恢复窗口")

        try:
            self.after(0, _do)
        except Exception:
            pass

    def _tray_run_now(self, icon=None, item=None) -> None:
        try:
            self.after(0, self._on_run_now)
        except Exception:
            pass

    def _tray_stop_auto(self, icon=None, item=None) -> None:
        try:
            self.after(0, self._on_stop_auto)
        except Exception:
            pass

    def _tray_quit(self, icon=None, item=None) -> None:
        def _do() -> None:
            self._shutdown_app()

        try:
            self.after(0, _do)
        except Exception:
            self._shutdown_app()

    def _hide_to_tray(self) -> None:
        self.withdraw()
        if _HAS_TRAY and getattr(self, "_tray", None) is not None:
            self._log("已最小化到系统托盘（右下角），自动签到继续运行；双击托盘图标可恢复")
        else:
            self.iconify()
            self._log("已最小化到任务栏（托盘不可用）")

    def _on_close(self) -> None:
        """关闭：最小化到托盘 / 完全退出 / 取消。"""
        if not _HAS_TRAY:
            choice = messagebox.askyesnocancel(
                "关闭窗口",
                "是否最小化到任务栏继续自动签到？\n\n是：最小化到任务栏\n否：完全退出\n取消：返回",
            )
            if choice is None:
                return
            if choice is True:
                self._pull_form_to_cfg()
                try:
                    save_config(self.cfg)
                except Exception:
                    pass
                self.iconify()
                self._log("窗口已最小化到任务栏")
                return
            self._shutdown_app()
            return

        choice = messagebox.askyesnocancel(
            "关闭窗口",
            "是否最小化到系统托盘继续自动签到？\n\n"
            "是：最小化到托盘（右下角图标），后台继续运行\n"
            "否：完全退出程序\n"
            "取消：返回，不关闭",
        )
        if choice is None:
            return
        if choice is True:
            self._pull_form_to_cfg()
            try:
                save_config(self.cfg)
            except Exception:
                pass
            self._hide_to_tray()
            return
        self._shutdown_app()

    def _shutdown_app(self) -> None:
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        try:
            self.scheduler.stop()
        except Exception:
            pass
        self._pull_form_to_cfg()
        try:
            save_config(self.cfg)
        except Exception:
            pass
        try:
            self._log("程序已退出")
        except Exception:
            pass
        tray = getattr(self, "_tray", None)
        self._tray = None
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        try:
            self.destroy()
        except Exception:
            pass
        os._exit(0)

    def _on_minimize_bg(self) -> None:
        self._pull_form_to_cfg()
        try:
            save_config(self.cfg)
        except Exception:
            pass
        if _HAS_TRAY:
            self._hide_to_tray()
        else:
            self.iconify()
            self._log("已最小化到任务栏")


def main() -> None:
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
