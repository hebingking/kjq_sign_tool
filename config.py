"""Load/save config.json."""
from __future__ import annotations

import json
import os
import sys
from typing import Optional

from models import AppConfig, Account


def app_dir() -> str:
    """Directory for config.json / run.log: exe dir when frozen, else script dir."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


CONFIG_PATH = os.path.join(app_dir(), "config.json")


def load_config(path: str = CONFIG_PATH) -> AppConfig:
    if not os.path.isfile(path):
        cfg = default_config()
        save_config(cfg, path)
        return cfg
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        cfg = AppConfig.from_dict(data)
        changed = False
        # 不变式：未锁定月份（req_month_locked=False）的账号，req_month 必须为空。
        # 旧版界面会把「表单显示的当月」回写进配置，跨月后就成了写死的上月 → signIn/v2 报 1501，
        # 且只有当时停留在表单里的那一个账号会被写坏。这里每次加载都兜底清理。
        if not cfg.month_auto_migrated:
            cfg.month_auto_migrated = True
            changed = True
        for acc in cfg.accounts:
            if not acc.req_month_locked and (acc.req_month or "").strip():
                acc.req_month = ""
                changed = True
        # 旧配置里业务参数为空时，回填抓包默认值
        for acc in cfg.accounts:
            before = acc.to_dict()
            acc.fill_empty_business_defaults()
            if acc.to_dict() != before:
                changed = True
        if changed or not data.get("accounts"):
            if not cfg.accounts:
                cfg = default_config()
            save_config(cfg, path)
        return cfg
    except Exception:
        cfg = default_config()
        try:
            save_config(cfg, path)
        except Exception:
            pass
        return cfg


def save_config(cfg: AppConfig, path: str = CONFIG_PATH) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg.to_dict(), f, ensure_ascii=False, indent=2)


def default_config() -> AppConfig:
    cfg = AppConfig()
    # 业务参数默认值来自抓包资料，可登录后/按号修改
    cfg.accounts = [
        Account(
            id="acc_001",
            name="账户1",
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
        ),
    ]
    return cfg


def config_path() -> str:
    return CONFIG_PATH
