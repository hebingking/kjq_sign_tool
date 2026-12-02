"""Batch run sign-in across selected accounts."""
from __future__ import annotations

import datetime
import random
import time
from typing import Callable

from actions import run_checked_actions
from models import Account, AppConfig

LogFn = Callable[[str], None]


def _today() -> str:
    return datetime.date.today().isoformat()


def run_for_accounts(
    cfg: AppConfig,
    accounts: list[Account],
    log: LogFn,
    skip_if_done_today: bool = True,
    stop_flag: Callable[[], bool] | None = None,
) -> dict:
    """Run checked actions for each account (selected list)."""
    want_any = bool(
        cfg.reward
        or cfg.task_center
        or getattr(cfg, "enable_role_sign", False)
        or getattr(cfg, "enable_makeup_sign", False)
    )
    if not want_any:
        log("请先勾选签到项目：奖励签到 / 任务中心签到 / 限时签到(角色签到v2) / 角色补签")
        return {"total": 0, "success": 0, "fail": 0, "skip": 0}

    targets = [a for a in accounts if a.selected]
    if not targets:
        log("没有勾选任何账户")
        return {"total": 0, "success": 0, "fail": 0, "skip": 0}

    today = _today()
    success = fail = skip = 0
    lo = max(0, int(cfg.delay_min))
    hi = max(lo, int(cfg.delay_max))

    for i, acc in enumerate(targets):
        if stop_flag and stop_flag():
            log("已停止自动/批量签到")
            break
        if not (acc.token or "").strip():
            log(f"[{acc.name}] 跳过：无 Token（可手动粘贴或先登录）")
            skip += 1
            continue
        if skip_if_done_today and acc.last_success_date == today:
            log(f"[{acc.name}] 跳过：今日已成功签到")
            skip += 1
            continue

        log(f"—— [{acc.name}] 开始执行 ——")
        try:
            result = run_checked_actions(cfg, acc, log)
        except Exception as e:
            log(f"[{acc.name}] 异常: {e}")
            fail += 1
            continue

        if result.get("ok"):
            acc.last_success_date = today
            success += 1
            log(f"[{acc.name}] 完成 {result.get('detail','')}")
        else:
            fail += 1
            if result.get("offline"):
                log(f"[{acc.name}] 账号掉线，本轮已停止后续请求（请重新登录后再执行）")
            else:
                log(f"[{acc.name}] 失败 {result.get('detail','')}")

        if i < len(targets) - 1:
            delay = random.randint(lo, hi) if hi > 0 else 1
            log(f"等待 {delay}s 后处理下一账户...")
            time.sleep(delay)

    summary = f"汇总：账户{len(targets)} | 成功{success} 失败{fail} 跳过{skip}"
    log(summary)
    return {"total": len(targets), "success": success, "fail": fail, "skip": skip}
