"""Login via sdkLogin — user enters SMS code received on their phone.
We do NOT call getSSmsCode / getSMS from this tool.
"""
from __future__ import annotations

import datetime
from typing import Any, Callable

from client import dig, find_jwt, post_form
from models import Account, AppConfig

LogFn = Callable[[str], None]


def sdk_login(
    cfg: AppConfig,
    acc: Account,
    mobile: str,
    code: str,
    log: LogFn,
) -> tuple[bool, str]:
    """POST /user/sdkLogin. Update acc.token on success."""
    mobile = (mobile or "").strip()
    code = (code or "").strip()
    if not mobile or not code:
        return False, "请填写手机号和验证码"
    if acc.dev_code:
        pass
    data = {
        "code": code,
        "devCode": acc.dev_code or "",
        "gameList": "",
        "mobile": mobile,
    }
    log(f"[{acc.name}] sdkLogin POST /user/sdkLogin mobile={mobile}")
    status, body = post_form(cfg, acc, "/user/sdkLogin", data)
    log(f"[{acc.name}] sdkLogin HTTP {status} body={_brief(body)}")

    if status != 200:
        return False, f"HTTP {status}"
    if not isinstance(body, dict):
        return False, "响应不是 JSON"

    biz = body.get("code")
    if biz is not None and str(biz) != "200":
        msg = body.get("msg") or body.get("message") or ""
        return False, f"业务码 {biz} {msg}".strip()

    token = None
    for p in cfg.token_paths:
        v = dig(body, p)
        if isinstance(v, str) and v.strip():
            token = v.strip()
            log(f"[{acc.name}] token from path {p}")
            break
    if not token:
        token = find_jwt(body)
        if token:
            log(f"[{acc.name}] token from JWT scan")

    if not token:
        return False, "响应中未找到 token，请检查响应或配置 token_paths"

    acc.token = token
    if not acc.cookie:
        acc.cookie = f"user_token={token}"
    elif "user_token=" not in acc.cookie:
        acc.cookie = f"user_token={token}; {acc.cookie}".strip("; ")

    for p in cfg.user_id_paths:
        v = dig(body, p)
        if v is not None and str(v).strip():
            acc.user_id = str(v).strip()
            log(f"[{acc.name}] userId={acc.user_id}")
            break

    acc.mobile = mobile
    acc.last_login_at = datetime.datetime.now().isoformat(timespec="seconds")
    log(f"[{acc.name}] 登录成功 token={token[:24]}...")
    return True, "登录成功"


def _brief(body: Any, limit: int = 220) -> str:
    s = str(body)
    return s if len(s) <= limit else s[:limit] + "..."
