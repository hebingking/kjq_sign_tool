"""Verify kjq sign-in API chain with provided token/cookie.
Writes credentials into config.json and calls APIs in order with step delays.
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import load_config, save_config
from client import post_form
from models import Account, current_month

# 凭证从环境变量读取，避免把真实 token 提交进仓库：
#   set KJQ_TOKEN=eyJ...      （或 user_token=eyJ...; acw_tc=...）
#   set KJQ_COOKIE=user_token=...
TOKEN = os.environ.get("KJQ_TOKEN", "").strip()
COOKIE = os.environ.get("KJQ_COOKIE", "").strip()

# 接口链路（与工具默认一致 + 登录后常见只读接口）
CHAIN = [
    ("POST", "/user/sdkLogin", None, "登录(验证用,通常已有token可跳过)"),
    ("POST", "/user/signIn/info", {}, "签到信息"),
    ("POST", "/user/signIn", {"gameId": "2", "geeTestData": ""}, "奖励/社区签到"),
    ("POST", "/encourage/level/getTaskProcess", {"gameId": "0", "userId": "28774289"}, "任务中心进度"),
    ("POST", "/encourage/signIn/v2", {
        "gameId": "3",
        "serverId": "76402e5b20be2c39f095a152090afddc",
        "roleId": "127114631",
        "userId": "28774289",
        "reqMonth": current_month(),
    }, "签到日历v2"),
    ("POST", "/user/mineV2", {}, "我的"),
    ("POST", "/user/role/findUserDefaultRole", {}, "默认角色"),
]

STEP_SEC = 2.0


def main() -> None:
    cfg = load_config()
    cfg.step_delay_min = STEP_SEC
    cfg.step_delay_max = STEP_SEC
    # fill first account
    if not cfg.accounts:
        cfg.accounts = [Account(id="acc_001", name="账户1")]
    acc = cfg.accounts[0]
    acc.name = acc.name or "账户1"
    acc.selected = True
    acc.token = TOKEN
    acc.cookie = COOKIE
    acc.user_id = "28774289"
    acc.mobile = acc.mobile or "13800000000"
    acc.fill_empty_business_defaults()
    save_config(cfg)
    print("config saved, token set for", acc.name)
    print("token[:40]=", TOKEN[:40])
    print("cookie[:60]=", COOKIE[:60])
    print("=" * 60)

    for i, (method, path, body, title) in enumerate(CHAIN):
        print(f"\n[{i+1}/{len(CHAIN)}] {title}  {method} {path}")
        if body is None:
            print("  SKIP (登录链路单独测时再用 mobile+code)")
        else:
            if method != "POST":
                print("  only POST implemented in this check")
            else:
                status, resp = post_form(cfg, acc, path, body)
                text = json.dumps(resp, ensure_ascii=False) if isinstance(resp, dict) else str(resp)
                if len(text) > 400:
                    text = text[:400] + "..."
                print(f"  HTTP {status}")
                print(f"  {text}")
        if i < len(CHAIN) - 1:
            print(f"  -- wait {STEP_SEC}s --")
            time.sleep(STEP_SEC)

    print("\n" + "=" * 60)
    print("链路验证结束。config.json 已写入 token/cookie。")
    print("界面请点「重新加载」或重启 main.py 查看。")


if __name__ == "__main__":
    main()
