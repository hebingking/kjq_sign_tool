"""Daily auto sign-in: planned_at + low-frequency watchdog (B + 5min).

- On start / new day: generate planned time in [start, end], persist to config
- Watchdog every N sec (default 300): run if now >= planned (within window);
  catch-up if still in window; notify if past end and missed
- Optional one-shot Timer toward planned_at for more punctual fire
"""
from __future__ import annotations

import datetime
import random
import threading
import time
from typing import Callable

from models import AppConfig
from runner import run_for_accounts

LogFn = Callable[[str], None]
SaveFn = Callable[[], None]


def _parse_hhmmss(s: str) -> int:
    """Parse HH:MM or HH:MM:SS -> seconds since midnight."""
    parts = (s or "00:00:00").strip().split(":")
    try:
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
        sec = int(parts[2]) if len(parts) > 2 else 0
        h = max(0, min(23, h))
        m = max(0, min(59, m))
        sec = max(0, min(59, sec))
        return h * 3600 + m * 60 + sec
    except Exception:
        return 0


def _sec_to_hhmmss(sec: int) -> str:
    sec = max(0, min(24 * 3600 - 1, int(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _today() -> str:
    return datetime.date.today().isoformat()


def _now_sec() -> int:
    n = datetime.datetime.now()
    return n.hour * 3600 + n.minute * 60 + n.second


def _all_selected_done(cfg: AppConfig) -> bool:
    today = _today()
    selected = [a for a in cfg.accounts if a.selected]
    if not selected:
        return False
    need = [
        a
        for a in selected
        if (a.token or "").strip() and a.last_success_date != today
    ]
    return len(need) == 0


def _any_pending(cfg: AppConfig) -> bool:
    today = _today()
    for a in cfg.accounts:
        if not a.selected:
            continue
        if (a.token or "").strip() and a.last_success_date != today:
            return True
    return False


class AutoScheduler:
    def __init__(
        self,
        get_cfg: Callable[[], AppConfig],
        log: LogFn,
        save: SaveFn,
        poll_sec: int | None = None,
    ):
        self._get_cfg = get_cfg
        self._log = log
        self._save = save
        self._poll_override = poll_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._timer: threading.Timer | None = None
        self._timer_date = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def poll_sec(self) -> int:
        if self._poll_override:
            return max(15, int(self._poll_override))
        cfg = self._get_cfg()
        w = int(getattr(cfg, "watchdog_sec", 300) or 300)
        return max(30, w)

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="kjq-auto", daemon=True)
        self._thread.start()
        self._log(f"自动签到已启动（方案B+兜底，每 {self.poll_sec}s 检查）")
        # 启动时立刻做一次计划同步/状态提示
        try:
            self._sync_plan_and_announce()
            self._arm_timer_if_needed()
        except Exception as e:
            self._log(f"启动计划同步异常: {e}")

    def stop(self) -> None:
        self._stop.set()
        self._cancel_timer()
        self._log("自动签到已请求停止")

    def _cancel_timer(self) -> None:
        t = self._timer
        self._timer = None
        if t is not None:
            try:
                t.cancel()
            except Exception:
                pass

    def _window_sec(self, cfg: AppConfig) -> tuple[int, int]:
        start_m = _parse_hhmmss(cfg.auto_start)
        end_m = _parse_hhmmss(cfg.auto_end)
        if end_m < start_m:
            end_m = start_m
        return start_m, end_m

    def _ensure_plan(self, cfg: AppConfig, log_generate: bool = True) -> str:
        """Ensure planned_time exists for today; return planned HH:MM:SS."""
        today = _today()
        start_s, end_s = self._window_sec(cfg)
        if cfg.planned_date != today or not cfg.planned_time:
            if (cfg.auto_strategy or "random").lower().startswith("start"):
                target = start_s
            else:
                target = random.randint(start_s, end_s) if end_s > start_s else start_s
            cfg.planned_date = today
            cfg.planned_time = _sec_to_hhmmss(target)
            try:
                self._save()
            except Exception:
                pass
            if log_generate:
                self._log(f"今日自动签到计划时刻: {cfg.planned_time}（范围 {cfg.auto_start}-{cfg.auto_end}）")
        return cfg.planned_time

    def _sync_plan_and_announce(self) -> None:
        cfg = self._get_cfg()
        if not cfg.auto_enabled:
            self._log("自动签到未启用")
            return
        if (
            not cfg.reward
            and not cfg.task_center
            and not getattr(cfg, "enable_role_sign", False)
            and not getattr(cfg, "enable_makeup_sign", False)
        ):
            self._log("自动签到：未勾选任何签到项目")
            return
        planned = self._ensure_plan(cfg, log_generate=True)
        start_s, end_s = self._window_sec(cfg)
        now = _now_sec()
        planned_s = _parse_hhmmss(planned)
        today = _today()
        if cfg.last_auto_run_date == today or _all_selected_done(cfg):
            self._log(f"今日已完成签到（计划时间 {planned}）")
            return
        if now > end_s:
            self._log(f"今日定时窗口已过（计划 {planned}，窗口至 {cfg.auto_end}），今日可能已错过")
        elif now < planned_s:
            self._log(f"将于今日 {planned} 执行签到（当前未到点）")
        elif now >= planned_s:
            self._log(f"已过计划时刻 {planned}，仍在窗口内，稍后兜底/立即尝试执行")

    def _arm_timer_if_needed(self) -> None:
        """One-shot timer toward planned_at for more punctual execution."""
        cfg = self._get_cfg()
        if not cfg.auto_enabled:
            return
        today = _today()
        planned = self._ensure_plan(cfg, log_generate=False)
        if cfg.planned_date != today:
            return
        if cfg.last_auto_run_date == today:
            return
        start_s, end_s = self._window_sec(cfg)
        now = _now_sec()
        planned_s = _parse_hhmmss(planned)
        if now > end_s or now < start_s:
            return
        delay = max(0, planned_s - now)
        self._cancel_timer()
        self._timer_date = today
        self._log(f"挂起定时器: {delay}s 后触发（目标 {planned}）")
        t = threading.Timer(delay, self._on_timer_fire)
        t.daemon = True
        self._timer = t
        t.start()

    def _on_timer_fire(self) -> None:
        if self._stop.is_set():
            return
        try:
            cfg = self._get_cfg()
            today = _today()
            if not cfg.auto_enabled:
                return
            if cfg.planned_date != today:
                return
            if cfg.last_auto_run_date == today or _all_selected_done(cfg):
                self._log("定时器触发但今日已完成，跳过")
                return
            start_s, end_s = self._window_sec(cfg)
            now = _now_sec()
            if now > end_s:
                self._log(f"定时器触发时已超出窗口（计划 {cfg.planned_time}）")
                return
            self._log(f"定时器触发，开始执行签到（计划 {cfg.planned_time}）")
            run_for_accounts(
                cfg, cfg.accounts, self._log, skip_if_done_today=True, stop_flag=self._stop.is_set
            )
            cfg.last_auto_run_date = today
            try:
                self._save()
            except Exception:
                pass
        except Exception as e:
            self._log(f"定时器执行异常: {e}")

    def _loop(self) -> None:
        # watchdog: low frequency catch-up / missed detection
        while not self._stop.is_set():
            try:
                cfg = self._get_cfg()
                if cfg.auto_enabled:
                    today = _today()
                    # new day or first plan
                    if cfg.planned_date != today:
                        self._sync_plan_and_announce()
                        self._arm_timer_if_needed()
                    planned = cfg.planned_time or self._ensure_plan(cfg, log_generate=False)
                    start_s, end_s = self._window_sec(cfg)
                    now = _now_sec()
                    planned_s = _parse_hhmmss(planned)
                    done = cfg.last_auto_run_date == today or _all_selected_done(cfg)
                    if done:
                        pass
                    elif now > end_s:
                        if _any_pending(cfg):
                            self._log(
                                f"[兜底] 今日已过窗口仍未完成（计划 {planned}，窗口至 {cfg.auto_end}）"
                            )
                            cfg.last_auto_run_date = cfg.last_auto_run_date  # no change
                    elif now >= planned_s and _any_pending(cfg):
                        self._log(f"[兜底] 已到/超过计划 {planned}，窗口内执行...")
                        run_for_accounts(
                            cfg,
                            cfg.accounts,
                            self._log,
                            skip_if_done_today=True,
                            stop_flag=self._stop.is_set,
                        )
                        if not _any_pending(cfg):
                            cfg.last_auto_run_date = today
                        try:
                            self._save()
                        except Exception:
                            pass
                    # re-arm timer if missing and still pending in window
                    if cfg.auto_enabled and _any_pending(cfg) and start_s <= now <= end_s:
                        if self._timer is None and self._timer_date != today:
                            self._arm_timer_if_needed()
            except Exception as e:
                self._log(f"自动签到兜底异常: {e}")
            self._stop.wait(self.poll_sec)
