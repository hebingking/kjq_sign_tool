"""HTTP client using stdlib urllib (no third-party deps)."""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

from models import Account, AppConfig

# Trust env/system certs; allow tools in test setups
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

# ---------------------------------------------------------------------------
# 掉线（登录失效）检测
# 库街区接口在 token 失效时仍返回 HTTP 200，靠业务码区分：
#   code=220 + msg「登录已过期，请重新登录」
# ---------------------------------------------------------------------------
AuthFailCb = Callable[[Account, str], None]
_AUTH_FAIL_CB: Optional[AuthFailCb] = None
_OFFLINE_ACC_IDS: set[str] = set()


def set_auth_fail_callback(cb: Optional[AuthFailCb]) -> None:
    global _AUTH_FAIL_CB
    _AUTH_FAIL_CB = cb


def reset_offline() -> None:
    """清空全部掉线记录（新一轮批量执行开始时用）。"""
    _OFFLINE_ACC_IDS.clear()


def clear_offline(acc: Account) -> None:
    """只清除指定账号的掉线记录：让掉线状态只对本次执行有效。"""
    _OFFLINE_ACC_IDS.discard(acc.id)


def is_offline(acc: Account) -> bool:
    return acc.id in _OFFLINE_ACC_IDS


def _probe_auth(acc: Account, body: object) -> None:
    if not isinstance(body, dict):
        return
    code = str(body.get("code") or "")
    msg = str(body.get("msg") or body.get("message") or "")
    offline = (
        code == "220"
        or "登录已过期" in msg
        or "请重新登录" in msg
        or "未登录" in msg
    )
    if not offline:
        return
    _OFFLINE_ACC_IDS.add(acc.id)
    cb = _AUTH_FAIL_CB
    if cb is not None:
        try:
            cb(acc, msg or f"code={code}")
        except Exception:
            pass


def build_headers(acc: Account, cfg: AppConfig, has_body: bool = True) -> dict[str, str]:
    app = cfg.app or {}
    cookie = (acc.cookie or "").strip()
    if not cookie and (acc.token or "").strip():
        cookie = f"user_token={acc.token.strip()}"
    h = {
        "Host": "api.kurobbs.com",
        "Accept-Encoding": "gzip",
        "Connection": "Keep-Alive",
        "channelId": str(app.get("channelId", "6")),
        "countryCode": str(app.get("countryCode", "US")),
        "devCode": acc.dev_code or "",
        "distinct_id": acc.distinct_id or "",
        "ip": str(app.get("ip", "10.0.2.15")),
        "lang": str(app.get("lang", "en")),
        "model": str(app.get("model", "sdk_gphone64_x86_64")),
        "osVersion": str(app.get("osVersion", "34")),
        "source": str(app.get("source", "android")),
        "User-Agent": str(app.get("userAgent", "okhttp/3.11.0")),
        "version": str(app.get("version", "3.3.0")),
        "versionCode": str(app.get("versionCode", "30300")),
    }
    if has_body:
        h["Content-Type"] = "application/x-www-form-urlencoded"
    if (acc.token or "").strip():
        h["token"] = acc.token.strip()
    if cookie:
        h["Cookie"] = cookie
    return h


def post_form(
    cfg: AppConfig,
    acc: Account,
    path: str,
    data: dict[str, Any],
    timeout: float = 20.0,
) -> tuple[int, dict[str, Any] | str]:
    """POST form-urlencoded. Returns (http_status, json_or_text)."""
    url = cfg.base_url.rstrip("/") + path
    body = urllib.parse.urlencode({k: "" if v is None else str(v) for k, v in data.items()})
    raw = body.encode("utf-8")
    headers = build_headers(acc, cfg, has_body=True)
    headers["Content-Length"] = str(len(raw))
    req = urllib.request.Request(url, data=raw, headers=headers, method="POST")
    status, body = _do_request(req, timeout)
    _probe_auth(acc, body)
    return status, body


def get(cfg: AppConfig, acc: Account, path: str, timeout: float = 20.0) -> tuple[int, dict[str, Any] | str]:
    url = cfg.base_url.rstrip("/") + path
    headers = build_headers(acc, cfg, has_body=False)
    req = urllib.request.Request(url, headers=headers, method="GET")
    status, body = _do_request(req, timeout)
    _probe_auth(acc, body)
    return status, body


def _do_request(req: urllib.request.Request, timeout: float) -> tuple[int, dict[str, Any] | str]:
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
            status = getattr(resp, "status", 200) or 200
            raw = resp.read()
            # try gzip
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                import gzip

                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            text = raw.decode("utf-8", errors="replace")
            try:
                return int(status), json.loads(text)
            except json.JSONDecodeError:
                return int(status), text
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
            try:
                return int(e.code), json.loads(body)
            except json.JSONDecodeError:
                return int(e.code), body
        except Exception:
            return int(e.code), str(e)
    except Exception as e:
        return 0, f"REQUEST_ERROR: {e}"


def dig(obj: Any, path: str) -> Any:
    """Get nested value by dotted path like data.token."""
    cur = obj
    if not path:
        return None
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def find_jwt(obj: Any) -> Optional[str]:
    """Recursively find a string that looks like a JWT."""
    if isinstance(obj, str):
        s = obj.strip()
        if s.startswith("eyJ") and s.count(".") >= 2:
            return s
        return None
    if isinstance(obj, dict):
        for v in obj.values():
            r = find_jwt(v)
            if r:
                return r
    if isinstance(obj, list):
        for v in obj:
            r = find_jwt(v)
            if r:
                return r
    return None
